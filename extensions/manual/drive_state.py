"""手动行驶的指令和失联停车。不接触 GPIO，方便在电脑上自测。"""

import time

ACTIONS = ("forward", "backward", "left", "right", "stop")
LABELS = {
    "forward": "前进",
    "backward": "后退",
    "left": "左转",
    "right": "右转",
    "stop": "停车",
}


class DriveState:
    def __init__(self, speed=25, watchdog=0.7, now=None):
        if speed < 1 or speed > 40:
            raise ValueError("占空比必须在 1～40 之间")
        self.speed = int(speed)
        self.watchdog = watchdog
        self.now = time.monotonic if now is None else now
        self.action = "stop"
        self.command = (0, 0)
        self.last = self.now()

    def speeds_for(self, action):
        speed = self.speed
        table = {
            "forward": (speed, speed),
            "backward": (-speed, -speed),
            "left": (-speed, speed),
            "right": (speed, -speed),
            "stop": (0, 0),
        }
        return table[action]

    def set_action(self, action):
        """刷新失联计时。动作改变时返回 True。"""
        if action not in ACTIONS:
            raise ValueError(action)
        self.last = self.now()
        if action == self.action:
            return False
        self.action = action
        self.command = self.speeds_for(action)
        return True

    def poll(self):
        """超过 watchdog 秒没有新指令时停车。发生停车时返回 True。"""
        if self.action != "stop" and self.now() - self.last > self.watchdog:
            self.action = "stop"
            self.command = (0, 0)
            return True
        return False


class HeldKeys:
    """记录正在按下的键。后按下的键优先，松开后回到仍按着的键。"""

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
    clock.t = 0.6
    assert state.poll() is False
    assert state.command == (25, 25)
    clock.t = 0.71
    assert state.poll() is True
    assert state.action == "stop"
    assert state.command == (0, 0)
    assert state.poll() is False
    state.set_action("left")
    clock.t = 1.0
    assert state.poll() is False
    try:
        state.set_action("fly")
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

    held = HeldKeys()
    mapping = {"w": "forward", "a": "left"}
    assert held.action(mapping) == "stop"
    held.press("w")
    held.press("w")
    assert held.action(mapping) == "forward"
    held.press("a")
    assert held.action(mapping) == "left"
    held.release("a")
    assert held.action(mapping) == "forward"
    held.clear()
    assert held.action(mapping) == "stop"
    print("行驶状态自测通过")


if __name__ == "__main__":
    self_test()
