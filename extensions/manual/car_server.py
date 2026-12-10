#!/usr/bin/env python3
"""树莓派端：推出摄像头画面，并接受电脑发来的 WASD 行驶指令。"""

import argparse
import math
import signal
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
from drive_state import ACTIONS, LABELS, DriveState
from jpeg_stream import extract

PORT = 8090


class App:
    service = None


class CameraUnavailable(Exception):
    pass


class CarService:
    def __init__(self, motors, drive):
        self.motors = motors
        self.drive = drive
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
        if path == "/":
            body = (
                "手动控制已启动。\n"
                "画面：/stream\n"
                "指令：POST /drive ，正文为 forward、backward、left、right 或 stop。\n"
            ).encode()
            self._send(200, body, "text/plain; charset=utf-8")
            return
        self._send(404, "没有这个路径。\n".encode(), "text/plain; charset=utf-8")

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path != "/drive":
            self._send(404, "没有这个路径。\n".encode(), "text/plain; charset=utf-8")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length < 0 or length > 32:
            App.service.on_drive("stop")
            self._send(400, "指令无法识别，已停车。\n".encode(), "text/plain; charset=utf-8")
            return
        raw = self.rfile.read(length).decode("ascii", "replace").strip().lower()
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
    server = None
    watchdog = None
    service = None
    try:
        camera = Camera(width, height, rotate=args.rotate, mirror=args.mirror)
        motors = Motors()
        service = CarService(motors, DriveState(speed=args.speed, watchdog=args.watchdog))
        App.service = service
        server = ReuseServer(("0.0.0.0", args.port), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        watchdog = threading.Thread(target=service.watchdog, daemon=True)
        watchdog.start()
        address = local_ip() or "小车IP"
        print(f"手动控制已启动，占空比 {args.speed}%，{args.watchdog:.1f} 秒无指令自动停车。")
        print(f"在电脑上执行：python3 extensions/manual/desktop.py {address}")
        print("请先确认周围空旷。按 Ctrl+C 停车并退出。", flush=True)
        service.capture_loop(camera, encode_jpeg)
    finally:
        if service is not None:
            service.shutdown()
        if watchdog is not None:
            watchdog.join(timeout=1)
        if server is not None:
            server.shutdown()
            server.server_close()
        if motors is not None:
            motors.close()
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
    service = CarService(motors, DriveState(speed=25, watchdog=0.2))
    App.service = service
    server = ReuseServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    watchdog = threading.Thread(target=service.watchdog, daemon=True)
    watchdog.start()

    def post(text):
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/drive",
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
    finally:
        service.shutdown()
        watchdog.join(timeout=1)
        server.shutdown()
        server.server_close()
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
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("端口号必须在 1～65535 之间")
    if not math.isfinite(args.watchdog) or args.watchdog < 0.2:
        parser.error("失联停车时间不能短于 0.2 秒")
    try:
        DriveState(speed=args.speed, watchdog=args.watchdog)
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
