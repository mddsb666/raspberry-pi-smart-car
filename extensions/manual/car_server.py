#!/usr/bin/env python3
"""树莓派端：推出摄像头画面，并接受电脑发来的 WASD 行驶与云台俯仰指令。"""

import argparse
import json
import math
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from common.http_stream import ReuseServer, local_ip, respond_stream
from common.motors import FRAME_TIMEOUT
from drive_state import (
    ACTIONS,
    LABELS,
    TILT_ACTIONS,
    TILT_CENTER,
    TILT_CHANNEL,
    TILT_LABELS,
    TILT_MAX,
    TILT_MIN,
    TILT_STEP,
    DriveState,
    TiltState,
)
from jpeg_stream import extract

PORT = 8090


class App:
    service = None


class CameraUnavailable(Exception):
    pass


class TiltUnavailable(Exception):
    pass


def _move_servo(executable, channel, target, stop_event):
    process = subprocess.Popen([str(executable), "set-wide", str(channel), str(target)])
    deadline = time.monotonic() + 12
    while process.poll() is None:
        if stop_event.wait(0.05) or time.monotonic() >= deadline:
            process.terminate()
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            try:
                subprocess.run([str(executable), "off", str(channel)], timeout=2, check=True)
            except (OSError, subprocess.SubprocessError):
                pass
            return False
    if process.returncode != 0:
        try:
            subprocess.run([str(executable), "off", str(channel)], timeout=2, check=True)
        except (OSError, subprocess.SubprocessError):
            pass
        return False
    return True


class TiltController:
    """后台执行云台俯仰舵机动作，避免阻塞视频推流与行驶控制。"""

    def __init__(self, executable, state, stop_event, channel=TILT_CHANNEL, move_fn=None):
        self.executable = executable
        self.state = state
        self.stop_event = stop_event
        self.channel = int(channel)
        self.move_fn = move_fn
        self.condition = threading.Condition()
        self._applied = None
        self._requested = False
        self._force = False
        self._moving = False
        self._error = None

    def _snapshot_locked(self):
        pending = self._force or (self._requested and self.state.target != self._applied)
        return {
            "enabled": True,
            "channel": self.channel,
            "target": self.state.target,
            "angle": self._applied,
            "center": self.state.center,
            "min": self.state.min_angle,
            "max": self.state.max_angle,
            "moving": self._moving or pending,
            "error": self._error,
        }

    def status(self):
        with self.condition:
            return self._snapshot_locked()

    def command(self, action):
        if action not in TILT_ACTIONS:
            raise ValueError(action)
        with self.condition:
            self.state.apply(action)
            self._requested = True
            if action == "center":
                self._force = True
            self._error = None
            self.condition.notify_all()
            return self._snapshot_locked()

    def wake(self):
        with self.condition:
            self.condition.notify_all()

    def _has_work_locked(self):
        return self._force or (self._requested and self.state.target != self._applied)

    def run(self):
        while not self.stop_event.is_set():
            with self.condition:
                self.condition.wait_for(
                    lambda: self.stop_event.is_set() or self._has_work_locked(),
                    timeout=0.2,
                )
                if self.stop_event.is_set() or not self._has_work_locked():
                    continue
                target = self.state.target
                self._force = False
                self._moving = True

            ok = False
            error_text = None
            try:
                if self.move_fn is not None:
                    ok = bool(self.move_fn(target))
                else:
                    ok = _move_servo(self.executable, self.channel, target, self.stop_event)
                if not ok and not self.stop_event.is_set():
                    error_text = "云台舵机动作失败"
            except (OSError, subprocess.SubprocessError) as error:
                error_text = f"云台舵机调用失败：{error}"
                print(error_text, file=sys.stderr, flush=True)

            with self.condition:
                self._moving = False
                if ok:
                    self._applied = target
                    self._error = None
                    self._requested = self.state.target != self._applied
                else:
                    self._force = False
                    self._requested = False
                    if self._applied is not None:
                        self.state.target = self._applied
                    if error_text is not None:
                        self._error = error_text


class CarService:
    def __init__(self, motors, drive, tilt=None, tilt_reason="云台未启用"):
        self.motors = motors
        self.drive = drive
        self.tilt = tilt
        self.tilt_reason = tilt_reason
        self.motor_lock = threading.Lock()
        self._jpeg = None
        self._frame_at = None
        self.stop_event = threading.Event()
        self.shown = "stop"
        self.camera_failures = 0

    def stopped(self):
        return self.stop_event.is_set()

    def latest_jpeg(self):
        with self.motor_lock:
            return self._jpeg if self._camera_ready_locked() else None

    def _camera_ready_locked(self):
        return (self._frame_at is not None and
                self.drive.now() - self._frame_at < FRAME_TIMEOUT)

    def _apply_locked(self):
        self.motors.set_signed(*self.drive.command)
        if self.drive.action != self.shown:
            self.shown = self.drive.action
            print(f"动作：{LABELS[self.shown]}", flush=True)

    def on_drive(self, action):
        with self.motor_lock:
            if action not in ACTIONS:
                raise ValueError(action)
            if action != "stop" and (self.stopped() or not self._camera_ready_locked()):
                self._set_locked("stop")
                raise CameraUnavailable
            return self._set_locked(action)

    def tilt_status(self):
        if self.tilt is None:
            return {"enabled": False, "reason": self.tilt_reason}
        return self.tilt.status()

    def on_tilt(self, action):
        if action not in TILT_ACTIONS:
            raise ValueError(action)
        if self.stopped():
            raise TiltUnavailable("服务正在退出。")
        if self.tilt is None:
            raise TiltUnavailable(self.tilt_reason)
        snapshot = self.tilt.command(action)
        print(f"云台：{TILT_LABELS[action]} -> 目标 {snapshot['target']}°", flush=True)
        return snapshot

    def _set_locked(self, action):
        changed = self.drive.set_action(action)
        if changed:
            self._apply_locked()
        return changed

    def note_camera_failure(self):
        with self.motor_lock:
            self.camera_failures += 1
            self._jpeg = None
            self._frame_at = None
            self._set_locked("stop")
            return self.camera_failures == 1

    def note_camera_frame(self, jpeg, observed=None):
        with self.motor_lock:
            if self.stopped():
                return False
            recovered = not self._camera_ready_locked()
            self.camera_failures = 0
            self._jpeg = jpeg
            self._frame_at = self.drive.now() if observed is None else observed
            return recovered

    def shutdown(self):
        self.stop_event.set()
        if self.tilt is not None:
            self.tilt.wake()
        with self.motor_lock:
            self._jpeg = None
            self._frame_at = None
            self._set_locked("stop")

    def watchdog(self):
        while not self.stop_event.is_set():
            reason = None
            with self.motor_lock:
                if self.drive.action != "stop" and not self._camera_ready_locked():
                    self._set_locked("stop")
                    reason = "摄像头没有新画面，已停车。"
                elif self.drive.poll():
                    self._apply_locked()
                    reason = f"超过 {self.drive.watchdog:.1f} 秒没有指令，已停车。"
            if reason:
                print(reason, flush=True)
            self.stop_event.wait(0.05)

    def capture_loop(self, camera, encode_jpeg):
        has_frame = False
        while not self.stop_event.is_set():
            began = self.drive.now()
            try:
                frame = camera.read()
                observed = self.drive.now()
                jpeg = encode_jpeg(frame) if frame is not None else None
            except Exception as error:
                if self.note_camera_failure():
                    print(f"无法获取摄像头画面，已停车：{error}", file=sys.stderr)
                self.stop_event.wait(0.1)
                continue
            # 首次启动可能要等待相机预热；没有首帧时，行驶请求始终被拒绝。
            now = self.drive.now()
            if (jpeg is None or now - observed >= FRAME_TIMEOUT
                    or (has_frame and observed - began >= FRAME_TIMEOUT)):
                if self.note_camera_failure():
                    print("摄像头未提供可用画面，已停车。", flush=True)
                self.stop_event.wait(0.05)
                continue
            has_frame = True
            if self.note_camera_frame(jpeg, observed):
                print("摄像头画面已就绪，可以连接电脑端。", flush=True)


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.request.settimeout(3.0)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        service = App.service
        if path == "/stream":
            respond_stream(self, service.latest_jpeg, service.stopped)
            return
        if path == "/tilt":
            self._send_json(200, service.tilt_status())
            return
        if path == "/":
            body = (
                "手动控制已启动。\n"
                "画面：/stream\n"
                "行驶：POST /drive ，正文为 forward、backward、left、right 或 stop。\n"
                "云台：GET /tilt 查询状态，POST /tilt 正文为 up、down 或 center。\n"
            ).encode()
            self._send(200, body, "text/plain; charset=utf-8")
            return
        self._send(404, "没有这个路径。\n".encode(), "text/plain; charset=utf-8")

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path == "/drive":
            self._handle_drive()
            return
        if path == "/tilt":
            self._handle_tilt()
            return
        self._send(404, "没有这个路径。\n".encode(), "text/plain; charset=utf-8")

    def _read_action(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = -1
        if length < 0 or length > 32:
            return None
        return self.rfile.read(length).decode("ascii", "replace").strip().lower()

    def _handle_drive(self):
        raw = self._read_action()
        if raw is None:
            App.service.on_drive("stop")
            self._send(400, "指令无法识别，已停车。\n".encode(), "text/plain; charset=utf-8")
            return
        try:
            App.service.on_drive(raw)
        except CameraUnavailable:
            self._send(503, "摄像头没有新画面，保持停车。\n".encode(), "text/plain; charset=utf-8")
            return
        except ValueError:
            App.service.on_drive("stop")
            self._send(400, "无效指令，已停车。\n".encode(), "text/plain; charset=utf-8")
            return
        self._send(200, b"ok\n", "text/plain; charset=utf-8")

    def _handle_tilt(self):
        raw = self._read_action()
        if raw is None:
            self._send_json(400, {"error": "云台指令无法识别。"})
            return
        try:
            snapshot = App.service.on_tilt(raw)
        except TiltUnavailable as error:
            self._send_json(503, {"error": str(error)})
            return
        except ValueError:
            self._send_json(400, {"error": "无效云台指令，仅支持 up、down 或 center。"})
            return
        self._send_json(200, snapshot)

    def _send_json(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(code, body, "application/json; charset=utf-8")

    def _send(self, code, body, content_type):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        if self.path.startswith("/stream"):
            return
        super().log_message(fmt, *args)


def find_servo_executable(explicit):
    if explicit is not None:
        path = explicit.resolve()
        if not (path.is_file() and os.access(path, os.X_OK)):
            raise SystemExit(f"找不到可执行的舵机程序：{path}")
        return path
    for candidate in (ROOT.parent / "task25" / "servo_angle", ROOT.parent / "build" / "servo_angle"):
        resolved = candidate.resolve()
        if resolved.is_file() and os.access(resolved, os.X_OK):
            return resolved
    return None


def run_car(args):
    try:
        from common.camera import Camera
        from common.http_stream import encode_jpeg
        from common.motors import Motors
    except ImportError as error:
        raise SystemExit(
            "树莓派端需要 python3-opencv 和 python3-rpi.gpio。\n"
            f"导入失败：{error}"
        ) from error
    width = args.width or 640
    height = args.height or 480
    camera = None
    motors = None
    i2c = None
    server = None
    watchdog = None
    tilt_worker = None
    service = None
    try:
        tilt = None
        tilt_reason = "云台未启用"
        if args.no_tilt:
            tilt_reason = "已通过 --no-tilt 禁用云台"
        else:
            servo = find_servo_executable(args.servo)
            if servo is None:
                tilt_reason = "未找到舵机程序（task25/servo_angle 或 build/servo_angle）"
                print(f"{tilt_reason}，仅启用行驶控制。", flush=True)
            else:
                import fcntl

                try:
                    i2c = Path("/dev/i2c-1").open("rb")
                    fcntl.flock(i2c, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except FileNotFoundError as error:
                    if args.servo is not None:
                        raise SystemExit(f"无法打开 /dev/i2c-1：{error}") from error
                    tilt_reason = "未检测到 /dev/i2c-1"
                    print("未检测到 /dev/i2c-1，云台俯仰控制已禁用。", flush=True)
                except OSError as error:
                    if i2c is not None:
                        i2c.close()
                        i2c = None
                    raise SystemExit(f"无法使用云台接口，请先退出其他云台控制程序：{error}") from error
                else:
                    tilt_state = TiltState(
                        center=args.tilt_center,
                        min_angle=args.tilt_min,
                        max_angle=args.tilt_max,
                        step=args.tilt_step,
                        reverse=args.reverse_tilt,
                    )
                    tilt = TiltController(
                        servo,
                        tilt_state,
                        threading.Event(),
                        channel=args.tilt_channel,
                    )

        camera = Camera(width, height, rotate=args.rotate, mirror=args.mirror)
        motors = Motors()
        service = CarService(motors, DriveState(speed=args.speed, watchdog=args.watchdog),
                             tilt=tilt, tilt_reason=tilt_reason)
        if tilt is not None:
            tilt.stop_event = service.stop_event
            tilt_worker = threading.Thread(target=tilt.run, daemon=True)
            tilt_worker.start()
        App.service = service
        server = ReuseServer(("0.0.0.0", args.port), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        watchdog = threading.Thread(target=service.watchdog, daemon=True)
        watchdog.start()
        address = local_ip() or "小车IP"
        print(f"手动控制已启动，占空比 {args.speed}%，{args.watchdog:.1f} 秒无指令自动停车。")
        if tilt is not None:
            print(
                f"云台俯仰控制已启用：PW{args.tilt_channel}，范围 {args.tilt_min}°～{args.tilt_max}°，"
                f"中位 {args.tilt_center}°，步进 {args.tilt_step}°。"
            )
        print(f"在电脑上执行：python3 extensions/manual/desktop.py {address}")
        print("请先确认周围空旷。按 Ctrl+C 停车并退出。", flush=True)
        service.capture_loop(camera, encode_jpeg)
    finally:
        if service is not None:
            service.shutdown()
        if tilt_worker is not None:
            tilt_worker.join(timeout=2)
        if watchdog is not None:
            watchdog.join(timeout=1)
        if server is not None:
            server.shutdown()
            server.server_close()
        if motors is not None:
            motors.close()
        if i2c is not None:
            i2c.close()
        if camera is not None:
            camera.close()
        if motors is not None:
            print("手动控制已退出，电机已停止。", flush=True)


def self_test():
    class FakeMotors:
        def __init__(self):
            self.commands = []

        def set_signed(self, left, right):
            self.commands.append((int(left), int(right)))

        def stop(self):
            self.set_signed(0, 0)

        def close(self):
            self.stop()

    motors = FakeMotors()
    moved = []
    move_done = threading.Event()

    def fake_move(angle):
        moved.append(angle)
        move_done.set()
        return True

    stop_event = threading.Event()
    tilt = TiltController(
        Path("servo_angle"),
        TiltState(center=10, min_angle=0, max_angle=30, step=3),
        stop_event,
        channel=14,
        move_fn=fake_move,
    )
    service = CarService(motors, DriveState(speed=25, watchdog=0.2), tilt=tilt)
    tilt.stop_event = service.stop_event
    tilt_worker = threading.Thread(target=tilt.run, daemon=True)
    tilt_worker.start()
    App.service = service
    server = ReuseServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    watchdog = threading.Thread(target=service.watchdog, daemon=True)
    watchdog.start()

    def post(text, endpoint="/drive"):
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}{endpoint}",
            data=text.encode(),
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=2) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()

    try:
        jpeg = b"\xff\xd8" + b"jpeg-body" + b"\xff\xd9"
        assert post("forward")[0] == 503
        assert post("stop")[0] == 200
        service.note_camera_frame(jpeg)
        status, body = post("forward")
        assert status == 200 and body == b"ok\n"
        assert motors.commands == [(25, 25)]
        post("forward")
        assert motors.commands == [(25, 25)]
        status, _body = post("fly")
        assert status == 400
        assert motors.commands[-1] == (0, 0)
        service.note_camera_frame(jpeg)
        post("left")
        assert motors.commands[-1] == (-25, 25)
        time.sleep(0.45)
        assert motors.commands[-1] == (0, 0)

        service.note_camera_frame(jpeg)
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/stream", timeout=2) as response:
            data = b""
            deadline = time.monotonic() + 2
            while b"\xff\xd9" not in data and time.monotonic() < deadline:
                data += response.read(128)
        frames, _rest = extract(data)
        assert frames == [jpeg]

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2) as response:
            page = response.read().decode()
        assert "POST /drive" in page
        assert post("right")[0] == 200
        assert service.note_camera_failure() is True
        assert motors.commands[-1] == (0, 0)
        assert service.note_camera_failure() is False
        assert service.latest_jpeg() is None
        assert post("right")[0] == 503
        assert motors.commands[-1] == (0, 0)
        service.note_camera_frame(jpeg, service.drive.now() - FRAME_TIMEOUT)
        assert service.latest_jpeg() is None
        assert post("right")[0] == 503
        service.note_camera_frame(jpeg)
        assert post("right")[0] == 200

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/tilt", timeout=2) as response:
            tilt_info = json.loads(response.read().decode())
        assert tilt_info["enabled"] is True and tilt_info["target"] == 10
        assert moved == []

        move_done.clear()
        status, body = post("up", "/tilt")
        assert status == 200 and json.loads(body.decode())["target"] == 7
        assert move_done.wait(timeout=1)
        assert moved[-1] == 7

        move_done.clear()
        status, body = post("down", "/tilt")
        assert status == 200 and json.loads(body.decode())["target"] == 10
        assert move_done.wait(timeout=1)
        assert moved[-1] == 10

        move_done.clear()
        status, body = post("center", "/tilt")
        assert status == 200 and json.loads(body.decode())["target"] == 10
        assert move_done.wait(timeout=1)
        assert moved[-1] == 10

        assert post("fly", "/tilt")[0] == 400
    finally:
        service.shutdown()
        tilt_worker.join(timeout=1)
        watchdog.join(timeout=1)
        server.shutdown()
        server.server_close()

    no_tilt_service = CarService(FakeMotors(), DriveState(speed=25, watchdog=0.2),
                                 tilt=None, tilt_reason="未找到舵机程序")
    assert no_tilt_service.tilt_status() == {"enabled": False, "reason": "未找到舵机程序"}
    try:
        no_tilt_service.on_tilt("up")
    except TiltUnavailable:
        pass
    else:
        raise AssertionError("未启用云台时应拒绝俯仰指令")
    print("手动控制服务自测通过")


def parse_args(argv):
    parser = argparse.ArgumentParser(description="小车摄像头手动控制服务")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--speed", type=int, default=25, help="占空比 1～40，默认 25")
    parser.add_argument("--watchdog", type=float, default=0.7, help="失联多少秒后停车")
    parser.add_argument("--width", type=int, default=None)
    parser.add_argument("--height", type=int, default=None)
    parser.add_argument("--rotate", type=int, choices=(0, 90, 180, 270), default=0)
    parser.add_argument("--mirror", action="store_true")
    parser.add_argument("--servo", type=Path, default=None,
                        help="俯仰舵机程序路径，默认自动查找 task25/servo_angle 或 build/servo_angle")
    parser.add_argument("--tilt-channel", type=int, choices=range(16), default=TILT_CHANNEL,
                        help="俯仰舵机通道，默认 14")
    parser.add_argument("--tilt-center", type=int, default=TILT_CENTER,
                        help="俯仰中位角度，默认 10")
    parser.add_argument("--tilt-min", type=int, default=TILT_MIN,
                        help="俯仰最小角度，默认 0")
    parser.add_argument("--tilt-max", type=int, default=TILT_MAX,
                        help="俯仰最大角度，默认 30")
    parser.add_argument("--tilt-step", type=int, default=TILT_STEP,
                        help="每次俯仰调节步进角度，默认 3")
    parser.add_argument("--reverse-tilt", action="store_true",
                        help="反转云台俯仰方向")
    parser.add_argument("--no-tilt", action="store_true",
                        help="禁用云台俯仰控制")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("端口号必须在 1～65535 之间")
    if not math.isfinite(args.watchdog) or args.watchdog < 0.2:
        parser.error("失联停车时间不能短于 0.2 秒")
    try:
        DriveState(speed=args.speed, watchdog=args.watchdog)
        TiltState(
            center=args.tilt_center,
            min_angle=args.tilt_min,
            max_angle=args.tilt_max,
            step=args.tilt_step,
            reverse=args.reverse_tilt,
        )
    except ValueError as error:
        parser.error(str(error))
    return args


def main(argv):
    if "--self-test" in argv:
        self_test()
        return 0
    args = parse_args(argv)
    signal.signal(signal.SIGTERM, terminate)
    run_car(args)
    return 0


def terminate(_signum, _frame):
    raise KeyboardInterrupt


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        raise SystemExit(130)
