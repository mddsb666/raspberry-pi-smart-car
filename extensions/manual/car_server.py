#!/usr/bin/env python3
"""树莓派端：推出摄像头画面，并接受电脑发来的 WASD 行驶指令。"""

import argparse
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
from drive_state import LABELS, DriveState
from jpeg_stream import extract

PORT = 8090


class App:
    service = None


class CarService:
    def __init__(self, motors, drive):
        self.motors = motors
        self.drive = drive
        self.motor_lock = threading.Lock()
        self.frame_lock = threading.Lock()
        self._jpeg = None
        self.stop_event = threading.Event()
        self.shown = "stop"
        self.camera_failures = 0

    def stopped(self):
        return self.stop_event.is_set()

    def latest_jpeg(self):
        with self.frame_lock:
            return self._jpeg

    def set_jpeg(self, jpeg):
        with self.frame_lock:
            self._jpeg = jpeg

    def _apply_locked(self):
        self.motors.set_signed(*self.drive.command)
        if self.drive.action != self.shown:
            self.shown = self.drive.action
            print(f"动作：{LABELS[self.shown]}", flush=True)

    def on_drive(self, action):
        with self.motor_lock:
            changed = self.drive.set_action(action)
            if changed:
                self._apply_locked()
            return changed

    def note_camera_failure(self):
        self.camera_failures += 1
        if self.camera_failures == 5:
            self.on_drive("stop")
            return True
        return False

    def note_camera_frame(self, jpeg):
        self.camera_failures = 0
        self.set_jpeg(jpeg)

    def watchdog(self):
        while not self.stop_event.is_set():
            changed = False
            with self.motor_lock:
                if self.drive.poll():
                    self._apply_locked()
                    changed = True
            if changed:
                print(f"超过 {self.drive.watchdog:.1f} 秒没有指令，已停车。", flush=True)
            self.stop_event.wait(0.05)

    def capture_loop(self, camera, encode_jpeg):
        while not self.stop_event.is_set():
            try:
                frame = camera.read()
            except Exception as error:
                print(f"读取摄像头失败：{error}", file=sys.stderr)
                if self.note_camera_failure():
                    print("摄像头连续读取失败，已停车。", flush=True)
                self.stop_event.wait(0.1)
                continue
            if frame is None:
                if self.note_camera_failure():
                    print("摄像头连续没有画面，已停车。", flush=True)
                self.stop_event.wait(0.05)
                continue
            jpeg = encode_jpeg(frame)
            if jpeg is not None:
                self.note_camera_frame(jpeg)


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
            service.stop_event.set()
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
        status, body = post("forward")
        assert status == 200 and body == b"ok\n"
        assert motors.commands == [(25, 25)]
        post("forward")
        assert motors.commands == [(25, 25)]
        status, _body = post("fly")
        assert status == 400
        assert motors.commands[-1] == (0, 0)
        post("left")
        assert motors.commands[-1] == (-25, 25)
        time.sleep(0.45)
        assert motors.commands[-1] == (0, 0)

        jpeg = b"\xff\xd8" + b"jpeg-body" + b"\xff\xd9"
        service.set_jpeg(jpeg)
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
        assert service.note_camera_failure() is False
        assert service.note_camera_failure() is False
        assert service.note_camera_failure() is False
        assert service.note_camera_failure() is False
        post("right")
        assert service.note_camera_failure() is True
        assert motors.commands[-1] == (0, 0)
    finally:
        service.stop_event.set()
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
    if args.watchdog < 0.2:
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
    run_car(args)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        raise SystemExit(130)
