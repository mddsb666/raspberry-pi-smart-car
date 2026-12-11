"""手动行驶的连续游戏操控、弧线转向、档位调速与失联停车。不接触 GPIO，方便电脑自测。"""

import math
import time

MIN_SPEED = 1
MAX_SPEED = 40
GEARS = (18, 25, 35)
ARC_TURN_FACTOR = 0.78

ACTIONS = (
    "forward",
    "backward",
    "left",
    "right",
    "forward_left",
    "forward_right",
    "backward_left",
    "backward_right",
    "stop",
)

LABELS = {
    "forward": "前进",
    "backward": "后退",
    "left": "原地左转",
    "right": "原地右转",
    "forward_left": "左前弧线",
    "forward_right": "右前弧线",
    "backward_left": "左后倒车",
    "backward_right": "右后倒车",
    "stop": "停车",
}

EN_LABELS = {
    "forward": "FWD",
    "backward": "REV",
    "left": "SPIN L",
    "right": "SPIN R",
    "forward_left": "FWD-L",
    "forward_right": "FWD-R",
    "backward_left": "REV-L",
    "backward_right": "REV-R",
    "stop": "STOP",
}

ACTION_VECTORS = {
    "forward": (1.0, 0.0),
    "backward": (-1.0, 0.0),
    "left": (0.0, -1.0),
    "right": (0.0, 1.0),
    "forward_left": (1.0, -1.0),
    "forward_right": (1.0, 1.0),
    "backward_left": (-1.0, -1.0),
    "backward_right": (-1.0, 1.0),
    "stop": (0.0, 0.0),
}


def validate_speed(speed):
    if isinstance(speed, bool) or not isinstance(speed, (int, float)) or not math.isfinite(speed):
        raise ValueError("占空比必须是有限数值")
    value = int(round(speed))
    if not MIN_SPEED <= value <= MAX_SPEED:
        raise ValueError(f"占空比必须在 {MIN_SPEED}～{MAX_SPEED} 之间")
    return value


def mix_vector(throttle, steer, speed):
    """将连续摇杆/按键矢量 (throttle, steer) 映射为左右轮占空比与语义动作。"""
    if (
        isinstance(throttle, bool)
        or isinstance(steer, bool)
        or not math.isfinite(throttle)
        or not math.isfinite(steer)
    ):
        raise ValueError("油门与转向必须是有限数值")
    speed = validate_speed(speed)
    t = max(-1.0, min(1.0, float(throttle)))
    s = max(-1.0, min(1.0, float(steer)))

    if abs(t) < 0.05 and abs(s) < 0.05:
        return (0, 0), "stop"

    if abs(t) < 0.05:
        turn = max(1, int(round(speed * abs(s))))
        if s > 0:
            return (turn, -turn), "right"
        return (-turn, turn), "left"

    if abs(s) < 0.05:
        drive = max(1, int(round(speed * abs(t))))
        if t > 0:
            return (drive, drive), "forward"
        return (-drive, -drive), "backward"

    outer = max(1, int(round(speed * abs(t))))
    inner = int(round(outer * max(0.0, 1.0 - ARC_TURN_FACTOR * abs(s))))
    if t > 0:
        if s > 0:
            return (outer, inner), "forward_right"
        return (inner, outer), "forward_left"
    if s > 0:
        return (-outer, -inner), "backward_right"
    return (-inner, -outer), "backward_left"


class DriveState:
    def __init__(self, speed=25, watchdog=0.7, now=None):
        self.speed = validate_speed(speed)
        self.watchdog = float(watchdog)
        self.now = time.monotonic if now is None else now
        self.action = "stop"
        self.command = (0, 0)
        self.throttle = 0.0
        self.steer = 0.0
        self.active_speed = self.speed
        self.last = self.now()

    def speeds_for(self, action):
        if action not in ACTION_VECTORS:
            raise ValueError(action)
        t, s = ACTION_VECTORS[action]
        command, _ = mix_vector(t, s, self.speed)
        return command

    def set_speed(self, speed):
        """修改默认档位速度；若正在行驶则同步更新输出。"""
        new_speed = validate_speed(speed)
        self.speed = new_speed
        if self.action == "stop":
            self.active_speed = new_speed
            return False
        return self.set_vector(self.throttle, self.steer, speed=new_speed)

    def set_action(self, action, speed=None):
        """刷新失联计时。指令实际轮速或动作改变时返回 True。"""
        if action not in ACTION_VECTORS:
            raise ValueError(action)
        t, s = ACTION_VECTORS[action]
        return self.set_vector(t, s, speed=speed)

    def set_vector(self, throttle, steer, speed=None):
        """以游戏式连续油门/转向更新状态，刷新失联计时。输出变化返回 True。"""
        effective_speed = self.speed if speed is None else validate_speed(speed)
        command, action = mix_vector(throttle, steer, effective_speed)
        self.last = self.now()
        changed = (command != self.command) or (action != self.action)
        self.throttle = 0.0 if action == "stop" else max(-1.0, min(1.0, float(throttle)))
        self.steer = 0.0 if action == "stop" else max(-1.0, min(1.0, float(steer)))
        self.active_speed = effective_speed
        self.action = action
        self.command = command
        return changed

    def poll(self):
        """超过 watchdog 秒没有新指令时停车。发生停车时返回 True。"""
        if (self.action != "stop" or self.command != (0, 0)) and self.now() - self.last > self.watchdog:
            self.action = "stop"
            self.command = (0, 0)
            self.throttle = 0.0
            self.steer = 0.0
            return True
        return False

    def snapshot(self):
        return {
            "action": self.action,
            "label": LABELS.get(self.action, self.action),
            "left": self.command[0],
            "right": self.command[1],
            "throttle": round(self.throttle, 2),
            "steer": round(self.steer, 2),
            "speed": self.speed,
            "active_speed": self.active_speed,
            "max_speed": MAX_SPEED,
            "watchdog": self.watchdog,
        }


class DriveKeys:
    """支持 W/A/S/D 同时按下产生弧线转向，且对向键互消的游戏按键器。"""

    def __init__(self):
        self._pressed = set()

    def press(self, key):
        self._pressed.add(key)

    def release(self, key):
        self._pressed.discard(key)

    def clear(self):
        self._pressed.clear()

    def vector(self, mapping):
        """mapping 将按键值映射到 'forward'/'backward'/'left'/'right'。"""
        dirs = {mapping[key] for key in self._pressed if key in mapping}
        throttle = (1.0 if "forward" in dirs else 0.0) - (1.0 if "backward" in dirs else 0.0)
        steer = (1.0 if "right" in dirs else 0.0) - (1.0 if "left" in dirs else 0.0)
        return throttle, steer

    def action(self, mapping):
        t, s = self.vector(mapping)
        _, name = mix_vector(t, s, 25)
        return name


class HeldKeys:
    """记录正在按下的键。后按下的键优先，松开后回到仍按着的键（兼容保留）。"""

    def __init__(self):
        self._order = []

    def press(self, key):
        if key not in self._order:
            self._order.append(key)

    def release(self, key):
        try:
            self._order.remove(key)
        except ValueError:
            return

    def clear(self):
        self._order.clear()

    def action(self, mapping):
        for key in reversed(self._order):
            if key in mapping:
                return mapping[key]
        return "stop"


def self_test():
    class Clock:
        def __init__(self):
            self.t = 0.0

        def __call__(self):
            return self.t

    clock = Clock()
    state = DriveState(speed=25, watchdog=0.7, now=clock)
    assert state.set_action("forward") is True
    assert state.command == (25, 25)
    assert state.set_action("forward") is False
    assert state.speeds_for("backward") == (-25, -25)
    assert state.speeds_for("left") == (-25, 25)
    assert state.speeds_for("right") == (25, -25)

    # 组合键弧线转向与冲刺速度
    assert state.set_vector(1.0, 1.0) is True
    assert state.action == "forward_right"
    assert state.command[0] == 25 and 0 < state.command[1] < 25
    assert state.set_vector(1.0, -1.0, speed=35) is True
    assert state.action == "forward_left"
    assert state.command[1] == 35 and 0 < state.command[0] < 35
    assert state.set_vector(-1.0, 1.0, speed=25) is True
    assert state.action == "backward_right"
    assert state.command[0] == -25 and -25 < state.command[1] < 0

    clock.t = 0.6
    assert state.poll() is False
    clock.t = 1.35
    assert state.poll() is True
    assert state.action == "stop"
    assert state.command == (0, 0)
    assert state.poll() is False

    state.set_action("left")
    assert state.set_speed(32) is True
    assert state.command == (-32, 32)
    clock.t = 1.5
    assert state.poll() is False

    for bad in ("fly", ""):
        try:
            state.set_action(bad)
        except ValueError:
            pass
        else:
            raise AssertionError("非法指令应被拒绝")
    try:
        DriveState(speed=41, now=clock)
    except ValueError:
        pass
    else:
        raise AssertionError("超过 40% 的占空比应被拒绝")

    keys = DriveKeys()
    mapping = {"w": "forward", "s": "backward", "a": "left", "d": "right"}
    assert keys.vector(mapping) == (0.0, 0.0)
    keys.press("w")
    keys.press("d")
    assert keys.vector(mapping) == (1.0, 1.0)
    assert keys.action(mapping) == "forward_right"
    keys.press("a")
    assert keys.vector(mapping) == (1.0, 0.0)
    keys.release("a")
    keys.release("d")
    assert keys.vector(mapping) == (1.0, 0.0)
    keys.clear()
    assert keys.action(mapping) == "stop"

    held = HeldKeys()
    held.press("w")
    held.press("a")
    assert held.action(mapping) == "left"
    held.release("a")
    assert held.action(mapping) == "forward"
    print("行驶状态自测通过")


if __name__ == "__main__":
    self_test()
