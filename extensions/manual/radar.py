#!/usr/bin/env python3
"""独立雷达扫描：舵机 PW12 带动超声波探头左右扫描，把距离画成扇形雷达图并推流。

不驱动车轮，只转动超声波舵机并测距。在树莓派运行后，电脑浏览器打开
http://小车IP:8091/ 即可看到雷达图。--self-test 可在电脑上验证绘制与扫描逻辑。
"""

import argparse
import math
import os
import signal
import subprocess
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
        "雷达脚本需要 python3-opencv 和 python3-numpy。\n"
        f"导入失败：{error}"
    ) from error

from common.http_stream import ReuseServer, encode_jpeg, local_ip, respond_stream

CHANNEL = 12
CENTER = 90
PORT = 8091
CANVAS = 480
MAX_DISTANCE_CM = 200
RINGS = (50, 100, 150, 200)
SETTLE_SECONDS = 0.08
SWEEP_MIN = 45
SWEEP_MAX = 135
SWEEP_STEP = 5
SAMPLES_PER_ANGLE = 1
SERVO_TIMEOUT = 12


class App:
    jpeg = None
    stop_event = threading.Event()
    frame_lock = threading.Lock()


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
    raise SystemExit("找不到舵机程序（task25/servo_angle 或 build/servo_angle），请用 --servo 指定。")


def move_servo(executable, channel, target, stop_event):
    process = subprocess.Popen([str(executable), "set-wide", str(channel), str(target)])
    deadline = time.monotonic() + SERVO_TIMEOUT
    while process.poll() is None:
        if stop_event.wait(0.05) or time.monotonic() >= deadline:
            process.terminate()
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            off_servo(executable, channel)
            return False
    if process.returncode != 0:
        off_servo(executable, channel)
        return False
    return True


def off_servo(executable, channel):
    try:
        subprocess.run([str(executable), "off", str(channel)], timeout=2, check=True)
    except (OSError, subprocess.SubprocessError):
        pass


class ServoController:
    """直接通过 I²C 控制 PCA9685，免去每次启动子进程与缓动，舵机持续供电。

    复刻 task20/servo_test.c 的角度换算与 task20/pca9685.c 的寄存器写入，
    但不做缓动、不在每次定位后断电，从而把单次定位从约 1 秒压到毫秒级。
    """

    ADDRESS = 0x40
    FREQUENCY = 50
    MODE1 = 0x00
    PRESCALE = 0xFE
    LED0_ON_L = 0x06
    SLEEP_BIT = 0x10
    AUTOINC_BIT = 0x20
    RESTART_BIT = 0x80
    FULLOFF_BIT = 0x10

    def __init__(self, channel):
        try:
            import smbus2
            bus_cls = smbus2.SMBus
        except ImportError:
            try:
                import smbus
                bus_cls = smbus.SMBus
            except ImportError as error:
                raise RuntimeError("未找到 smbus2 或 smbus") from error
        self._bus = bus_cls(1)
        self._channel = channel
        self._setup_chip()

    def _setup_chip(self):
        mode1 = self._read8(self.MODE1) & 0x7F
        self._write8(self.MODE1, mode1 | self.AUTOINC_BIT)
        prescale = int(25000000.0 / (4096 * self.FREQUENCY) - 0.5)
        self._write8(self.MODE1, mode1 | self.SLEEP_BIT)
        self._write8(self.PRESCALE, prescale)
        self._write8(self.MODE1, mode1 & ~self.SLEEP_BIT)
        time.sleep(0.001)
        self._write8(self.MODE1, (mode1 & ~self.SLEEP_BIT) | self.RESTART_BIT)

    @staticmethod
    def _angle_to_ticks(angle):
        pulse_ms = 0.5 + angle / 90.0
        return int(pulse_ms * ServoController.FREQUENCY * 4096 / 1000 + 0.5)

    def _reg_base(self):
        return self.LED0_ON_L + 4 * self._channel

    def set_angle(self, angle):
        ticks = self._angle_to_ticks(angle) & 0x0FFF
        reg = self._reg_base()
        self._write16(reg, 0)
        self._write16(reg + 2, ticks)
        return True

    def off(self):
        reg = self._reg_base()
        off_h = self._read8(reg + 3)
        self._write8(reg + 3, off_h | self.FULLOFF_BIT)

    def _write8(self, reg, value):
        self._bus.write_byte_data(self.ADDRESS, reg, value & 0xFF)

    def _write16(self, reg, value):
        self._bus.write_word_data(self.ADDRESS, reg, value & 0xFFFF)

    def _read8(self, reg):
        return self._bus.read_byte_data(self.ADDRESS, reg)

    def close(self):
        try:
            self.off()
        finally:
            self._bus.close()


class SubprocessServo:
    """servo_angle 子进程回退方案，接口与 ServoController 一致。"""

    def __init__(self, executable, channel):
        self._executable = executable
        self._channel = channel

    def set_angle(self, angle):
        return move_servo(self._executable, self._channel, angle, App.stop_event)

    def off(self):
        off_servo(self._executable, self._channel)


def next_index(index, direction, length):
    index += direction
    if index >= length:
        return max(0, length - 2), -1
    if index < 0:
        return min(length - 1, 1), 1
    return index, direction


def polar_to_pixel(angle, distance, cx, cy, radius, max_distance):
    theta = math.radians(angle - CENTER)
    r = radius * min(distance, max_distance) / max_distance
    x = int(cx + r * math.sin(theta))
    y = int(cy - r * math.cos(theta))
    return x, y


def read_distance(motors, samples=SAMPLES_PER_ANGLE):
    total = 0.0
    count = 0
    for _ in range(samples):
        if App.stop_event.is_set():
            break
        value = motors.read_distance_cm()
        if value is not None:
            total += value
            count += 1
    return total / count if count else None


def draw_radar(samples, current_angle, current_distance, *,
               canvas=CANVAS, max_distance=MAX_DISTANCE_CM):
    img = np.full((canvas, canvas, 3), 18, dtype=np.uint8)
    cx = canvas // 2
    cy = canvas - 30
    radius = canvas - 60

    for ring in RINGS:
        if ring > max_distance:
            continue
        r = int(radius * ring / max_distance)
        cv2.ellipse(img, (cx, cy), (r, r), 0, 180, 360, (55, 55, 55), 1)
        cv2.putText(img, f"{ring}", (cx + 4, cy - r + 12),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.4, (110, 110, 110), 1)

    for deg in range(-90, 91, 30):
        theta = math.radians(deg)
        x = int(cx + radius * math.sin(theta))
        y = int(cy - radius * math.cos(theta))
        cv2.line(img, (cx, cy), (x, y), (45, 45, 45), 1)
        lx = int(cx + (radius + 14) * math.sin(theta)) - 10
        ly = int(cy - (radius + 14) * math.cos(theta)) + 4
        cv2.putText(img, f"{deg}", (lx, ly), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (110, 110, 110), 1)

    cv2.line(img, (cx, cy), (cx, cy - radius), (70, 70, 70), 1)

    points = []
    for angle, distance in samples:
        if distance is None or distance <= 0:
            continue
        points.append(polar_to_pixel(angle, distance, cx, cy, radius, max_distance))
    if len(points) >= 2:
        cv2.polylines(img, [np.array(points, dtype=np.int32)], False, (40, 200, 40), 2)
    for x, y in points:
        cv2.circle(img, (x, y), 4, (40, 220, 40), -1)

    theta = math.radians(current_angle - CENTER)
    rx = int(cx + radius * math.sin(theta))
    ry = int(cy - radius * math.cos(theta))
    cv2.line(img, (cx, cy), (rx, ry), (0, 160, 255), 1)

    cv2.circle(img, (cx, cy), 6, (255, 255, 255), -1)
    cv2.putText(img, "car", (cx - 12, cy + 22), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (180, 180, 180), 1)

    dist_text = f"{current_distance:.0f}cm" if current_distance else "--"
    cv2.putText(img, f"angle {current_angle}  dist {dist_text}  pts {len(points)}",
                (8, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (210, 210, 210), 1)
    cv2.putText(img, "Radar PW12", (8, canvas - 8),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (160, 160, 160), 1)
    return img


def run_scan(motors, servo, sweep_min, sweep_max, step, stop_event):
    angles = list(range(sweep_min, sweep_max + 1, step))
    if not angles:
        angles = [CENTER]
    index = 0
    direction = 1
    samples = []
    sample_lock = threading.Lock()

    def upsert(angle, distance):
        with sample_lock:
            for i, (existing, _value) in enumerate(samples):
                if existing == angle:
                    samples[i] = (angle, distance)
                    return
            samples.append((angle, distance))
            samples.sort()

    while not stop_event.is_set():
        target = angles[index]
        try:
            ok = servo.set_angle(target)
        except OSError as error:
            print(f"舵机写入失败：{error}", file=sys.stderr, flush=True)
            stop_event.set()
            break
        if not ok:
            if not stop_event.is_set():
                print("舵机移动失败，停止雷达扫描。", file=sys.stderr, flush=True)
                stop_event.set()
            break
        if stop_event.is_set():
            break
        time.sleep(SETTLE_SECONDS)
        distance = read_distance(motors)
        upsert(target, distance)
        with sample_lock:
            snapshot = list(samples)
        img = draw_radar(snapshot, target, distance)
        jpeg = encode_jpeg(img)
        if jpeg is not None:
            with App.frame_lock:
                App.jpeg = jpeg
        dist_text = f"{distance:.0f}cm" if distance else "无回波"
        print(f"角度 {target}°：{dist_text}", flush=True)
        index, direction = next_index(index, direction, len(angles))


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.request.settimeout(3.0)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/stream":
            respond_stream(self, self._latest_jpeg, App.stop_event.is_set)
            return
        if path == "/":
            body = (
                "<!DOCTYPE html><html><head><meta charset='utf-8'><title>雷达</title>"
                "</head><body style='margin:0;background:#111'>"
                "<img src='/stream' style='width:100%'></body></html>"
            ).encode()
            self._send(200, body, "text/html; charset=utf-8")
            return
        self._send(404, b"not found\n", "text/plain; charset=utf-8")

    def _latest_jpeg(self):
        with App.frame_lock:
            return App.jpeg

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


def reserve_i2c():
    import fcntl

    device = Path("/dev/i2c-1").open("rb")
    try:
        fcntl.flock(device, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        device.close()
        raise
    return device


def run_radar(args):
    from common.motors import Motors

    i2c = None
    motors = None
    server = None
    scan_thread = None
    servo = None
    try:
        i2c = reserve_i2c()
        motors = Motors()
        motors.enable_range()
        try:
            servo = ServoController(args.channel)
            print("舵机控制：I²C 直驱（快速模式）。", flush=True)
        except (RuntimeError, OSError) as error:
            executable = find_servo_executable(args.servo)
            servo = SubprocessServo(executable, args.channel)
            print(f"I²C 直驱不可用（{error}），回退到 servo_angle 子进程（较慢）。",
                  file=sys.stderr, flush=True)
        server = ReuseServer(("0.0.0.0", args.port), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        scan_thread = threading.Thread(
            target=run_scan,
            args=(motors, servo, args.sweep_min, args.sweep_max, args.step,
                  App.stop_event),
            daemon=True,
        )
        scan_thread.start()
        address = local_ip() or "小车IP"
        print(f"雷达扫描已启动，PW{args.channel}，范围 {args.sweep_min}°～{args.sweep_max}°，"
              f"步进 {args.step}°。", flush=True)
        print(f"在电脑浏览器打开：http://{address}:{args.port}/", flush=True)
        print("Ctrl+C 退出并关闭舵机输出。", flush=True)
        while not App.stop_event.is_set():
            App.stop_event.wait(0.5)
    finally:
        App.stop_event.set()
        if scan_thread is not None:
            scan_thread.join(timeout=2)
        if server is not None:
            server.shutdown()
            server.server_close()
        if motors is not None:
            motors.close()
        if servo is not None:
            servo.off()
        if i2c is not None:
            i2c.close()
        if motors is not None:
            print("雷达扫描已退出，舵机输出已关闭。", flush=True)


def self_test():
    cx, cy, radius = 240, 450, 420
    x, y = polar_to_pixel(90, 100, cx, cy, radius, MAX_DISTANCE_CM)
    assert (x, y) == (240, 240), (x, y)
    x, y = polar_to_pixel(0, 100, cx, cy, radius, MAX_DISTANCE_CM)
    assert (x, y) == (30, 450), (x, y)
    x, y = polar_to_pixel(180, 100, cx, cy, radius, MAX_DISTANCE_CM)
    assert (x, y) == (450, 450), (x, y)
    x, y = polar_to_pixel(90, 400, cx, cy, radius, MAX_DISTANCE_CM)
    assert (x, y) == (240, 30), (x, y)

    index, direction = 0, 1
    sequence = []
    for _ in range(10):
        sequence.append(index)
        index, direction = next_index(index, direction, 4)
    assert sequence == [0, 1, 2, 3, 2, 1, 0, 1, 2, 3], sequence

    index, direction = 0, 1
    single = []
    for _ in range(4):
        single.append(index)
        index, direction = next_index(index, direction, 1)
    assert single == [0, 0, 0, 0], single

    samples = [(45, 80), (60, None), (90, 120), (120, 70), (135, 250)]
    img = draw_radar(samples, 90, 120)
    assert img.shape == (CANVAS, CANVAS, 3)
    pixel = img[cy, cx]
    assert pixel[0] > 200 and pixel[1] > 200 and pixel[2] > 200
    forward = img[240, 240]
    assert not (forward[0] > 200 and forward[1] > 200 and forward[2] > 200)

    img_empty = draw_radar([], 90, None)
    assert img_empty.shape == (CANVAS, CANVAS, 3)
    print("雷达绘制与扫描自测通过")


def parse_args(argv):
    parser = argparse.ArgumentParser(description="超声波雷达扫描与推流")
    parser.add_argument("--port", type=int, default=PORT, help="HTTP 端口，默认 8091")
    parser.add_argument("--channel", type=int, default=CHANNEL, help="超声波舵机通道，默认 12")
    parser.add_argument("--sweep-min", type=int, default=SWEEP_MIN, help="扫描起始角度")
    parser.add_argument("--sweep-max", type=int, default=SWEEP_MAX, help="扫描结束角度")
    parser.add_argument("--step", type=int, default=SWEEP_STEP, help="扫描步进角度")
    parser.add_argument("--servo", type=Path, default=None, help="舵机程序路径，默认自动查找")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("端口号必须在 1～65535 之间")
    if not 0 <= args.sweep_min <= 180 or not 0 <= args.sweep_max <= 180:
        parser.error("扫描角度必须在 0～180 度之间")
    if args.sweep_min > args.sweep_max:
        parser.error("扫描起始角度不能大于结束角度")
    if args.step < 1 or args.step > 90:
        parser.error("步进必须在 1～90 度之间")
    return args


def request_stop(_signum, _frame):
    App.stop_event.set()


def main(argv):
    if argv == ["--self-test"]:
        self_test()
        return 0
    args = parse_args(argv)
    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    run_radar(args)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        raise SystemExit(130)