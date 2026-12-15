#!/usr/bin/env python3
"""双路夹线循迹，自动判断左右直角。默认仅观察，实车需加 --drive。"""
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


class CornerTest(Controller):
    """只在指定方向的单个直角前启动，首次对应探头压线触发。"""
    def __init__(self, args):
        super().__init__(args.turn_ms, args.turn_pwm)
        self.target = args.corner
        self.advance = args.advance_ms
        self.accept_ms = args.corner_min_ms
        self.limit_ms = args.corner_limit_ms
        self.trigger = self.pivot = self.white = self.hit = None
        self.cleared = self.found = self.done = False

    def step(self, ms, left, right):
        if self.halted:
            return self.halted, 0, 0
        if self.done or not self.target:
            return super().step(ms, left, right)
        inside = right if self.target == "right" else left
        if self.trigger is None:
            if not inside:
                return super().step(ms, left, right)
            self.trigger = ms
            self.side = "右" if self.target == "right" else "左"
        if ms - self.trigger < self.advance:
            return "直角前移", BASE, BASE
        if self.pivot is None:
            self.pivot = ms
        elapsed = ms - self.pivot
        if elapsed >= self.limit_ms:
            return self.stop(f"直角寻线超时({elapsed}毫秒)")
        if not (left or right):
            if self.white is None:
                self.white = ms
            if ms - self.white >= 25:
                if self.found:
                    self.done = True
                    self.side = self.turn_start = self.last_single = self.previous = None
                    _, a, b = super().step(ms, left, right)
                    return f"直角结束({elapsed}毫秒)", a, b
                self.cleared = True
            self.hit = None
        else:
            self.white = None
            # 原线离开后，内侧探头再次扫到黑线，再等它进入两探头间。
            if self.cleared and elapsed >= self.accept_ms and inside:
                if self.hit is None:
                    self.hit = ms
                if ms - self.hit >= 10:
                    self.found = True
            else:
                self.hit = None
        if elapsed < self.accept_ms:
            return self.steer("直角起转")
        return self.steer("直角对正" if self.found else "直角寻线")


class Tracker(Controller):
    """识别直线后的单侧短黑带。两个数字量无法唯一确定赛道形状。"""
    def __init__(self, args):
        super().__init__(args.turn_ms, args.turn_pwm)
        self.args = args
        self.corner = None
        self.straight = None
        self.candidate = None
        self.release = None
        self.cross = self.double_since = None
        self.block_until = 0

    def reject(self, ms, left, right, reason):
        self.candidate = None
        action, a, b = self.follow(ms, left, right)
        return f"{action}（未入弯：{reason}）", a, b

    def follow(self, ms, left, right):
        result = super().step(ms, left, right)
        if result[0] == "直行":
            if self.straight is None:
                self.straight = ms
        else:
            self.straight = None
        return result

    def step(self, ms, left, right):
        if self.halted:
            return self.halted, 0, 0
        if self.args.corner == "off":
            return self.follow(ms, left, right)
        if self.corner:
            result = self.corner.step(ms, left, right)
            if self.corner.halted:
                return self.stop(self.corner.halted)
            if self.corner.done:
                self.corner = None
                self.block_until = ms + 1000
                self.straight = ms
                self.previous, self.since = (0, 0), ms
            return result

        # 只容忍测宽途中很短的双黑毛刺，持续双黑仍按十字处理。
        if self.candidate and left and right and self.release is None:
            if self.double_since is None:
                self.double_since = ms
            if ms - self.double_since < 20:
                return "双黑复核", BASE, BASE
        # 采样间隔较长时，按上一段双黑实际持续时间判断。
        confirmed = self.double_since is not None and ms - self.double_since >= 20
        if confirmed:
            self.cross = self.double_since
        self.double_since = None
        # 双黑优先按十字通过，避免把进入和离开时的单黑当成直角。
        if confirmed or (left and right):
            self.candidate = self.straight = None
            if self.cross is None:
                self.cross = ms
            if ms - self.cross >= CROSS_LIMIT:
                return self.stop("双黑超时")
            self.block_until = ms + 100
            self.turn_start = self.side = self.last_single = self.previous = None
            return "路口直行", BASE, BASE
        if self.cross is not None:
            if ms < self.block_until:
                return "离开路口", BASE, BASE
            self.cross = None

        if self.candidate is None:
            eligible = (self.straight is not None and ms >= self.block_until
                        and ms - self.straight >= self.args.straight_ms)
            if not eligible and left != right and self.straight is not None:
                reason = "出弯保护" if ms < self.block_until else f"直行仅{ms-self.straight}毫秒"
                return self.reject(ms, left, right, reason)
            if not eligible or left == right:
                return self.follow(ms, left, right)
            self.candidate = (ms, left, right)
            self.straight = self.release = None

        start, l0, r0 = self.candidate
        age = ms - start
        if left or right:
            if (left, right) != (l0, r0):
                return self.reject(ms, left, right, "另一侧压线")
            if self.release is not None:
                if ms - self.release > 22:
                    return self.reject(ms, left, right, "前移时再次压线")
                self.release = None
            if age > self.args.max_pulse_ms:
                return self.reject(ms, left, right, f"压线过长{age}毫秒")
            return "左测宽" if l0 else "右测宽", BASE, BASE

        if self.release is None:
            self.release = ms
        width = self.release - start
        if ms - self.release < 25:
            return "确认离线", BASE, BASE
        if not self.args.pulse_ms <= width <= self.args.max_pulse_ms:
            return self.reject(ms, l0, r0, f"压线{width}毫秒超出范围")
        if age < self.args.advance_ms:
            side = "左" if l0 else "右"
            return f"{side}直角前移（压线{width}毫秒）", BASE, BASE

        # 前移从最初压线算起，测宽时间已经计入。
        self.candidate = None
        self.corner = CornerTest(self.args)
        self.corner.target = "left" if l0 else "right"
        self.corner.trigger = start
        self.corner.side = "左" if l0 else "右"
        return self.corner.step(ms, left, right)


class Drive:
    """仅行驶模式创建电机对象，在 GPIO 清理前释放 PWM 引用。"""
    def __init__(self, gpio):
        self.gpio = gpio
        self.pwm = []
        self.direction = (22, 27, 25, 24)

    def init(self):
        for pin in (*self.direction, 18, 23):
            self.gpio.setup(pin, self.gpio.OUT, initial=self.gpio.LOW)
        for pin in (18, 23):
            self.pwm.append(self.gpio.PWM(pin, 1000))
            self.pwm[-1].start(0)

    def stop(self):
        for channel in self.pwm:
            channel.ChangeDutyCycle(0)

    def set_motor(self, a, b):
        self.stop()
        for pin, value in zip(self.direction, (a > 0, a < 0, b > 0, b < 0)):
            self.gpio.output(pin, value)
        self.pwm[0].ChangeDutyCycle(abs(a))
        self.pwm[1].ChangeDutyCycle(abs(b))

    def cleanup(self):
        try:
            try:
                self.stop()
            finally:
                while self.pwm:
                    self.pwm.pop().stop()
        finally:
            self.pwm.clear()
            self.gpio.cleanup()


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
    parser.add_argument("--corner", choices=("auto", "off", "left", "right"), default="auto",
                        help="auto 自动，off 普通循迹，left/right 单个直角测试")
    parser.add_argument("--advance-ms", type=int, choices=range(0, 601),
                        default=320, metavar="毫秒", help="直角转向前移时间 0～600 毫秒")
    parser.add_argument("--corner-min-ms", type=int, default=350, help="直角起转后开始判线的时间，单位毫秒")
    parser.add_argument("--corner-limit-ms", type=int, default=2000, help="直角旋转超时，单位毫秒")
    parser.add_argument("--straight-ms", type=int, default=250, help="自动识别前的连续直行时间")
    parser.add_argument("--pulse-ms", type=int, default=50, help="单黑最短持续毫秒数")
    parser.add_argument("--max-pulse-ms", type=int, default=190, help="单黑最长持续毫秒数")
    args = parser.parse_args()
    if not args.pulse_ms < args.max_pulse_ms <= 260:
        parser.error("单黑上限须大于下限且不超过260毫秒")
    if not 150 <= args.straight_ms <= 2500 or not 30 <= args.pulse_ms <= 140:
        parser.error("直行时间须为150～2500毫秒，单黑下限须为30～140毫秒")
    if args.corner == "auto" and args.advance_ms < args.max_pulse_ms + 30:
        parser.error("自动模式前移需比单黑上限至少多30毫秒，以便完成测宽")
    if not (100 <= args.corner_min_ms <= 1000 and args.corner_min_ms + 150 <= args.corner_limit_ms <= 2200):
        parser.error("直角判线起点须为100～1000毫秒，超时须至少多150毫秒且不超过2200毫秒")
    import RPi.GPIO as gpio
    pins = (13, 26) if args.swap else (26, 13)
    mode = "行驶" if args.drive else "观察"
    limit = args.seconds or (10 if args.drive else 60)
    folder = Path(__file__).resolve().parent / "logs"
    folder.mkdir(exist_ok=True)
    path = folder / f"v8_{mode}_{args.max_pulse_ms}_{args.straight_ms}_{args.pulse_ms}_{args.corner_min_ms}-{args.corner_limit_ms}_{args.corner}_{args.advance_ms}ms_{args.turn_ms}ms_{args.turn_pwm}pwm_{time.time_ns()}.csv"
    print(f"V8 {mode}模式，左 BCM{pins[0]}，右 BCM{pins[1]}，限时 {limit} 秒")
    print(f"原地纠偏，最短 {args.turn_ms} 毫秒，占空比 {args.turn_pwm}%")
    controller_type = Tracker if args.corner in ("auto", "off") else CornerTest
    if args.corner == "auto":
        print(f"自动直角，直行至少{args.straight_ms}毫秒，单黑{args.pulse_ms}～{args.max_pulse_ms}毫秒，前移{args.advance_ms}毫秒")
    elif args.corner != "off":
        print(f"单直角测试 {args.corner}，首次同侧黑线触发，前移 {args.advance_ms} 毫秒，起转后 {args.corner_min_ms}～{args.corner_limit_ms} 毫秒判线")
    print(f"日志 {path}，Ctrl+C 结束。下方为左右读数、动作和目标占空比。")
    controller = controller_type(args)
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
                motor = Drive(gpio)
                motor.init()
            start = time.monotonic()
            while not finished:
                left, right = read_pair(gpio, pins)
                ms = int((time.monotonic() - start) * 1000)
                if finished or ms >= limit * 1000:
                    break
                if paused_pair is not None and paused_pair != (left, right):
                    controller = controller_type(args)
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
