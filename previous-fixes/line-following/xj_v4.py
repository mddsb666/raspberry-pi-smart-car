#!/usr/bin/env python3
"""双路夹线循迹。默认仅观察，实车需加 --drive。"""
import argparse
import csv
import signal
import time
from pathlib import Path

# 以下时间单位为毫秒，速度为 PWM 占空比百分数。
BASE = 25
DEFAULT_TURN_MS, DEFAULT_PWM = 120, 40
DOUBLE_MS, RECENT_MS = 25, 100
TURN_LIMIT, CROSS_LIMIT, WHITE_LIMIT = 850, 450, 3000


class Controller:
    def __init__(self, turn_ms=DEFAULT_TURN_MS, pwm=DEFAULT_PWM):
        self.turn_ms = turn_ms
        self.pwm = pwm
        self.previous = None
        self.since = 0
        self.side = None
        self.last_single = None
        self.turn_start = None
        self.halted = None

    def stop(self, reason):
        self.halted = reason
        return reason, 0, 0

    def step(self, ms, left, right):
        if self.halted:
            return self.halted, 0, 0
        pair = left, right
        if pair != self.previous:
            self.since = ms
            self.previous = pair
        age = ms - self.since

        if pair == (0, 0):
            # 双白可能是居中，也可能已经出界。先回正，持续太久则停车。
            if age >= WHITE_LIMIT:
                return self.stop("双白超时")
            # 短暂压线时从首次触发算起，补足最短转向时间。检测到另一侧压线立即改向。
            if self.turn_start is not None and ms - self.turn_start < self.turn_ms:
                return self.steer("保持")
            self.turn_start = self.side = self.last_single = None
            return "直行", BASE, BASE

        if left != right:
            side = "左" if left else "右"
            if side != self.side or self.turn_start is None:
                self.turn_start = ms
            self.side = side
            self.last_single = ms
        else:
            # 双黑开始前有单侧压线才尝试急弯，短暂双黑先减速。
            if age >= CROSS_LIMIT:
                return self.stop("双黑超时")
            if age < DOUBLE_MS:
                return "确认双黑", 23, 23
            if self.last_single is None or self.since - self.last_single > RECENT_MS:
                self.side = self.turn_start = self.last_single = None
                return "路口直行", 25, 25

        duration = ms - self.turn_start
        if duration >= TURN_LIMIT:
            return self.stop("转向超时")
        return self.steer("原地转向")

    def steer(self, action):
        inner, outer = -self.pwm, self.pwm
        wheels = (inner, outer) if self.side == "左" else (outer, inner)
        return self.side + action, *wheels


def read_pair(gpio, pins):
    # 三次采样取多数，完全不配置中间探头。
    left = right = 0
    for i in range(3):
        if i:
            time.sleep(0.001)
        left += gpio.input(pins[0])
        right += gpio.input(pins[1])
    return int(left >= 2), int(right >= 2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--drive", action="store_true", help="实际驱动电机")
    parser.add_argument("--swap", action="store_true", help="交换左右探头")
    parser.add_argument("--seconds", type=int, choices=range(1, 121),
                        metavar="秒数", help="运行 1～120 秒，默认行驶 10 秒、观察 60 秒")
    parser.add_argument("--turn-ms", type=int, choices=range(50, 251), metavar="毫秒",
                        default=DEFAULT_TURN_MS, help="单侧压线最短转向时间 50～250 毫秒")
    parser.add_argument("--turn-pwm", type=int, choices=range(25, 51), metavar="占空比",
                        default=DEFAULT_PWM, help="转向占空比 25～50")
    args = parser.parse_args()
    import RPi.GPIO as gpio
    pins = (13, 26) if args.swap else (26, 13)
    mode = "行驶" if args.drive else "观察"
    limit = args.seconds or (10 if args.drive else 60)
    folder = Path(__file__).resolve().parent / "logs"
    folder.mkdir(exist_ok=True)
    path = folder / f"v4_{mode}_{args.turn_ms}ms_{args.turn_pwm}pwm_{time.time_ns()}.csv"
    print(f"V4 {mode}模式，左 BCM{pins[0]}，右 BCM{pins[1]}，限时 {limit} 秒")
    print(f"原地纠偏，最短 {args.turn_ms} 毫秒，占空比 {args.turn_pwm}%")
    print(f"日志 {path}，Ctrl+C 结束。下方为左右读数、动作和目标占空比。")
    controller = Controller(args.turn_ms, args.turn_pwm)
    motor = None
    previous = last_row = None
    paused_pair = None
    last_ms = -100
    finished = False

    def finish(*_):
        nonlocal finished
        finished = True

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, finish)
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["毫秒", "左探头", "右探头", "动作", "左目标%", "右目标%",
                         "模式", "左BCM", "右BCM"])
        gpio.setmode(gpio.BCM)
        try:
            for pin in pins:
                gpio.setup(pin, gpio.IN, pull_up_down=gpio.PUD_UP)
            if args.drive:
                import motor as driver
                driver.init()
                motor = driver
            start = time.monotonic()
            while not finished:
                left, right = read_pair(gpio, pins)
                ms = int((time.monotonic() - start) * 1000)
                if finished or ms >= limit * 1000:
                    break
                if paused_pair is not None and paused_pair != (left, right):
                    controller = Controller(args.turn_ms, args.turn_pwm)
                    paused_pair = None
                action, a, b = controller.step(ms, left, right)
                if motor and previous != (a, b):
                    if controller.halted:
                        motor.stop()
                    else:
                        motor.set_motor(a, b)
                    previous = a, b
                row = left, right, action, a, b
                if row != last_row or ms - last_ms >= 100:
                    writer.writerow([ms, *row, mode, *pins])
                    if row != last_row or ms // 1000 != last_ms // 1000:
                        print(f"{ms:6} ms  {left}{right}  {action}  {a:3} {b:3}")
                    last_row, last_ms = row, ms
                if controller.halted:
                    if motor:
                        break
                    # 观察时允许继续手动移动黑线，实车超时必须重新启动。
                    paused_pair = left, right
                time.sleep(0.005)
        finally:
            if motor:
                motor.cleanup()
            else:
                gpio.cleanup(list(pins))
        writer.writerow([int((time.monotonic()-start)*1000), "", "", "结束", 0, 0, mode, *pins])


if __name__ == "__main__":
    main()
