#!/usr/bin/env python3
"""识别纯蓝卡纸并跟随。丢失、太小或太近时停车。"""

import argparse
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    import cv2
    import numpy as np
except ImportError as error:
    raise SystemExit(
        "跟随程序需要在树莓派上安装 python3-opencv 和 python3-numpy。\n"
        f"导入失败：{error}"
    ) from error

from common.camera import Camera, add_camera_args
from common.http_stream import ReuseServer, encode_jpeg, local_ip, respond_stream
from common.motors import FRAME_TIMEOUT, Motors
from guide import decide, load_config, save_hsv
from tilt import CENTER as TILT_CENTER, CHANNEL as TILT_CHANNEL, TiltFollow, next_angle

CONFIG_PATH = Path(__file__).with_name("blue_card.json")
PORT = 8090
LOOP_SECONDS = 0.1
ARM_SECONDS = 1.0
CONFIRM_FRAMES = 3


class App:
    jpeg = None
    frame_at = None
    stop_event = threading.Event()
    frame_lock = threading.Lock()


class FollowDrive:
    def __init__(self, motors, stop_event, now=time.monotonic):
        self.motors = motors
        self.stop_event = stop_event
        self.now = now
        self.lock = threading.Lock()
        self.deadline = None

    def apply(self, left, right, frame_at):
        with self.lock:
            deadline = frame_at + FRAME_TIMEOUT
            if self.stop_event.is_set() or self.now() >= deadline:
                self._stop_locked()
                return False
            self.motors.set_signed(left, right)
            self.deadline = deadline
            return True

    def _stop_locked(self):
        self.deadline = None
        self.motors.stop()

    def stop(self):
        with self.lock:
            self._stop_locked()

    def poll(self):
        with self.lock:
            if self.deadline is not None and self.now() >= self.deadline:
                self._stop_locked()
                return True
        return False

    def watch(self):
        try:
            while not self.stop_event.wait(0.05):
                if self.poll():
                    print("超过 0.5 秒没有新视觉指令，已停车。", flush=True)
        finally:
            self.stop()


def find_blue(frame, lower, upper):
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, np.array(lower, np.uint8), np.array(upper, np.uint8))
    kernel = np.ones((5, 5), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    found = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    contours = found[-2]
    if not contours:
        return None, None, 0, mask, None
    contour = max(contours, key=cv2.contourArea)
    area = float(cv2.contourArea(contour))
    moments = cv2.moments(contour)
    if moments["m00"] == 0:
        return None, None, 0, mask, None
    cx = int(moments["m10"] / moments["m00"])
    cy = int(moments["m01"] / moments["m00"])
    return cx, cy, area, mask, contour


def annotate(frame, mask, contour, cx, cy, moving, config):
    height, width = frame.shape[:2]
    half = width / 2
    margin = int(config["deadzone"] * half)
    for column in (int(half - margin), int(half), int(half + margin)):
        color = (255, 255, 255) if column == int(half) else (160, 160, 160)
        cv2.line(frame, (column, 0), (column, height), color, 1)
    if contour is not None and cx is not None:
        color = (0, 255, 0) if moving else (0, 0, 255)
        x, y, box_width, box_height = cv2.boundingRect(contour)
        cv2.rectangle(frame, (x, y), (x + box_width, y + box_height), color, 2)
        cv2.circle(frame, (cx, cy), 5, color, -1)
    if width >= 160 and height >= 120:
        small = cv2.cvtColor(cv2.resize(mask, (160, 120)), cv2.COLOR_GRAY2BGR)
        frame[0:120, 0:160] = small
    return frame


def sample_card(camera, config_path):
    frame = None
    for _ in range(10):
        frame = camera.read()
        if frame is not None:
            break
        time.sleep(0.1)
    if frame is None:
        raise SystemExit("没有读到画面，无法采样。")
    height, width = frame.shape[:2]
    roi = frame[int(height * 0.4):int(height * 0.6), int(width * 0.4):int(width * 0.6)]
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    hue, saturation, value = (float(item) for item in np.median(hsv.reshape(-1, 3), axis=0))
    print(f"中央区域 HSV 中位数：H={hue:.0f} S={saturation:.0f} V={value:.0f}")
    if not 80 <= hue <= 145 or saturation < 50:
        raise SystemExit("中央区域不像蓝色卡纸。请把蓝卡充满画面中央，并避开蓝衣服和蓝色背景后重试。")
    lower = [
        max(80, int(round(hue)) - 12),
        max(40, int(round(saturation)) - 50),
        max(30, int(round(value)) - 70),
    ]
    upper = [min(145, int(round(hue)) + 12), 255, 255]
    save_hsv(config_path, lower, upper)
    print(f"已写入 {config_path}")
    print(f"HSV 下限 {lower}，上限 {upper}")
    print("下一步先运行：python3 extensions/follow/follow_blue.py --look")


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.request.settimeout(3.0)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/stream":
            def latest():
                with App.frame_lock:
                    if App.frame_at is not None and time.monotonic() - App.frame_at < FRAME_TIMEOUT:
                        return App.jpeg
                    return None

            respond_stream(self, latest, App.stop_event.is_set)
            return
        if path == "/":
            body = "蓝卡跟随预览。\n画面：/stream\n这个服务不接受行驶指令。\n".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_error(404)

    def log_message(self, fmt, *args):
        if self.path.startswith("/stream"):
            return
        super().log_message(fmt, *args)


def publish(frame, observed):
    jpeg = encode_jpeg(frame)
    if jpeg is None:
        return
    with App.frame_lock:
        App.jpeg = jpeg
        App.frame_at = observed


def follow(camera, motors, config, preview, ultrasonic, tilt=None):
    server = None
    if preview:
        try:
            server = ReuseServer(("0.0.0.0", PORT), Handler)
        except OSError as error:
            raise SystemExit(f"端口 {PORT} 无法监听：{error}。请先停下手动控制或其他推流程序。") from error
        threading.Thread(target=server.serve_forever, daemon=True).start()
        address = local_ip() or "小车IP"
        print(f"预览画面：python3 extensions/manual/desktop.py {address} --view", flush=True)

    seen = 0
    last_status = ""
    last_print = 0.0
    cached_distance = None
    last_range = 0.0
    started = time.monotonic()
    last_frame = None
    drive = FollowDrive(motors, App.stop_event) if motors is not None else None
    watchdog = threading.Thread(target=drive.watch, daemon=True) if drive is not None else None
    tilt_worker = threading.Thread(target=tilt.run, daemon=True) if tilt is not None else None
    if watchdog is not None:
        watchdog.start()
    if tilt_worker is not None:
        tilt_worker.start()
    try:
        while not App.stop_event.is_set():
            began = time.monotonic()
            try:
                frame = camera.read()
            except Exception as error:
                print(f"读取摄像头失败：{error}", file=sys.stderr)
                if drive is not None:
                    drive.stop()
                break
            observed = time.monotonic()
            if frame is None or observed - began >= FRAME_TIMEOUT:
                if drive is not None:
                    drive.stop()
                seen = 0
                last_frame = None
                if tilt is not None:
                    tilt.observe(None, 0, observed)
                if preview:
                    with App.frame_lock:
                        App.jpeg = None
                        App.frame_at = None
                App.stop_event.wait(0.05)
                continue
            if last_frame is None or observed - last_frame >= FRAME_TIMEOUT:
                seen = 0
            last_frame = observed
            height, width = frame.shape[:2]
            cx, cy, area, mask, contour = find_blue(frame, config["hsv_lower"], config["hsv_upper"])
            distance = None
            now = time.monotonic()
            if ultrasonic and now - last_range >= 0.3:
                cached_distance = motors.read_distance_cm()
                last_range = now
            if ultrasonic:
                distance = cached_distance
            left, right, status = decide(cx, area, width, height, distance, config)
            moving = left != 0 or right != 0
            if drive is not None and now - started < ARM_SECONDS:
                drive.stop()
                seen = 0
                moving = False
                status = "准备中，尚未驱动"
            elif drive is None:
                seen = CONFIRM_FRAMES if moving else 0
            elif not moving:
                seen = 0
                drive.stop()
            else:
                seen += 1
                if seen >= CONFIRM_FRAMES:
                    if not drive.apply(left, right, observed):
                        seen = 0
                        moving = False
                        status = "视觉结果超时，停车"
                else:
                    drive.stop()
                    status = status + "（确认中）"
                    moving = False
            if preview:
                publish(annotate(frame, mask, contour, cx, cy, moving, config), observed)
            if tilt is not None:
                tilt.observe(cy if moving else None, height, observed)
            if status != last_status or now - last_print >= 1:
                print(status, flush=True)
                last_status = status
                last_print = now
            remain = LOOP_SECONDS - (time.monotonic() - began)
            if remain > 0:
                App.stop_event.wait(remain)
    finally:
        App.stop_event.set()
        if watchdog is not None:
            watchdog.join()
        if tilt_worker is not None:
            tilt_worker.join()
        if server is not None:
            server.shutdown()
            server.server_close()


def request_stop(_signum, _frame):
    App.stop_event.set()


def self_test():
    class FakeMotors:
        command = (0, 0)

        def set_signed(self, left, right):
            self.command = (left, right)

        def stop(self):
            self.command = (0, 0)

    now = [0.0]
    motors = FakeMotors()
    event = threading.Event()
    drive = FollowDrive(motors, event, now=lambda: now[0])
    assert drive.apply(25, 20, 0)
    assert motors.command == (25, 20)
    now[0] = FRAME_TIMEOUT + 0.1
    assert drive.poll() and motors.command == (0, 0)
    assert not drive.apply(25, 25, 0)
    assert drive.apply(24, 25, now[0])
    event.set()
    assert not drive.apply(25, 25, now[0]) and motors.command == (0, 0)
    assert next_angle(10, 120, 240) == 10
    assert next_angle(10, 60, 240) == 7
    assert next_angle(10, 180, 240) == 13
    assert next_angle(10, 180, 240, reverse=True) == 7
    assert next_angle(1, 60, 240) == 0
    assert next_angle(29, 180, 240) == 30
    print("跟随视觉超时停车自测通过")


def main(argv):
    if argv == ["--self-test"]:
        self_test()
        return 0
    parser = argparse.ArgumentParser(description="纯蓝卡纸跟随")
    parser.add_argument("--sample", action="store_true", help="把画面中央的蓝卡写入 HSV 配置后退出")
    parser.add_argument("--look", action="store_true", help="只识别并推出预览，不驱动电机")
    parser.add_argument("--preview", action="store_true", help="跟随的同时推出带标记的画面")
    parser.add_argument("--ultrasonic", action="store_true", help="启用尚未校准的超声波，小于配置距离时停车")
    parser.add_argument("--tilt", action="store_true", help="用 PW14 追踪蓝卡的上下位置")
    parser.add_argument("--reverse-tilt", action="store_true", help="反转上下轴跟随方向")
    parser.add_argument("--servo", type=Path, default=ROOT.parent / "task25" / "servo_angle",
                        help="上下轴使用的舵机程序路径")
    parser.add_argument("--config", default=str(CONFIG_PATH))
    add_camera_args(parser)
    args = parser.parse_args(argv)
    if args.sample and (args.look or args.preview or args.ultrasonic or args.tilt):
        raise SystemExit("--sample 只采样，不能同时跟随或预览。")
    if args.look and args.preview:
        raise SystemExit("请只选一个：--look 只看不走，--preview 边走边看。")
    if args.look and args.tilt:
        raise SystemExit("观察模式保持舵机静止，使用 --preview --tilt 进行实车跟随。")
    servo = args.servo.resolve() if args.tilt else None
    if servo is not None and not (servo.is_file() and os.access(servo, os.X_OK)):
        raise SystemExit("找不到可执行的舵机程序，请通过 --servo 指定路径。")

    import signal
    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)

    width = args.width or 320
    height = args.height or 240
    config = load_config(args.config)
    camera = Camera(width, height, rotate=args.rotate, mirror=args.mirror)
    motors = None
    i2c = None
    tilt = None
    sampled = False
    try:
        if args.sample:
            sample_card(camera, args.config)
            sampled = True
            return 0
        if not args.look:
            if servo is not None:
                import fcntl

                try:
                    i2c = Path("/dev/i2c-1").open("rb")
                    fcntl.flock(i2c, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError as error:
                    raise SystemExit(f"无法使用云台接口，请先退出其他云台控制程序：{error}") from error
                tilt = TiltFollow(servo, App.stop_event, args.reverse_tilt)
                print(f"云台上下跟随使用 PW{TILT_CHANNEL}，中位 {TILT_CENTER}°。", flush=True)
            motors = Motors()
            if args.ultrasonic:
                motors.enable_range()
            print("1 秒后开始跟随。蓝卡放在车前约 40～80 厘米，周围留出空地。Ctrl+C 停车。", flush=True)
        else:
            print("只观察蓝卡，电机不会转动。Ctrl+C 退出。", flush=True)
        follow(camera, motors, config, preview=args.look or args.preview,
               ultrasonic=args.ultrasonic and motors is not None, tilt=tilt)
    finally:
        App.stop_event.set()
        if motors is not None:
            motors.close()
        if i2c is not None:
            i2c.close()
        camera.close()
        if sampled:
            print("采样结束。", flush=True)
        elif motors is not None:
            print("蓝卡跟随已退出，电机已停止。", flush=True)
        else:
            print("蓝卡观察已退出。", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        raise SystemExit(130)
