"""目标的上下跟随。横向误差继续交给小车车轮。"""

import subprocess
import sys
import threading
import time

from common.motors import FRAME_TIMEOUT


CHANNEL = 14
CENTER = 10
MIN_ANGLE = 0
MAX_ANGLE = 30
STEP = 3
DEADZONE = 0.18


def next_angle(angle, cy, height, reverse=False):
    offset = (cy - height / 2) / (height / 2)
    if abs(offset) <= DEADZONE:
        return angle
    step = STEP if offset > 0 else -STEP
    if reverse:
        step = -step
    return max(MIN_ANGLE, min(MAX_ANGLE, angle + step))


class TiltFollow:
    def __init__(self, executable, stop_event, reverse=False):
        self.executable = executable
        self.stop_event = stop_event
        self.reverse = reverse
        self.angle = CENTER
        self.latest = None
        self.condition = threading.Condition()

    def observe(self, cy, height, observed):
        with self.condition:
            self.latest = None if cy is None else (cy, height, observed)
            self.condition.notify()

    def _move(self, target):
        process = subprocess.Popen([self.executable, "set-wide", str(CHANNEL), str(target)])
        deadline = time.monotonic() + 12
        while process.poll() is None:
            if self.stop_event.wait(0.05) or time.monotonic() >= deadline:
                process.terminate()
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                    subprocess.run([self.executable, "off", str(CHANNEL)], timeout=2, check=True)
                return False
        if process.returncode != 0:
            subprocess.run([self.executable, "off", str(CHANNEL)], timeout=2, check=True)
            return False
        return True

    def run(self):
        while not self.stop_event.is_set():
            with self.condition:
                self.condition.wait_for(lambda: self.latest is not None or self.stop_event.is_set(), 0.1)
                sample, self.latest = self.latest, None
            if sample is None or self.stop_event.is_set():
                continue
            cy, height, observed = sample
            if time.monotonic() - observed >= FRAME_TIMEOUT:
                continue
            target = next_angle(self.angle, cy, height, self.reverse)
            if target == self.angle:
                continue
            try:
                if self._move(target):
                    self.angle = target
                    continue
            except (OSError, subprocess.SubprocessError) as error:
                print(f"云台上下轴控制失败：{error}", file=sys.stderr, flush=True)
            if not self.stop_event.is_set():
                print("云台没有完成调整，停止自动跟随。", file=sys.stderr, flush=True)
                self.stop_event.set()
