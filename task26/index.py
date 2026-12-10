import logging
import subprocess
import threading

from task24.server import ACTIONS, Motor
from task25.server import ADJUSTMENT_ANGLES, AXES, Gimbal


CHANNELS = {"pan": 13, "tilt": 14}
CENTERS = {"pan": 80, "tilt": 10}
LOGGER = logging.getLogger(__name__)


class Controls:
    def __init__(self, motor=None, servo=None):
        self.motor = Motor(motor)
        self.gimbal = Gimbal(CHANNELS, set(CHANNELS), servo, threading.Event(),
                             pan_center=CENTERS["pan"], tilt_center=CENTERS["tilt"],
                             calibrating=True)
        self.live = motor is not None and servo is not None

    def status(self):
        return {
            "live": self.live,
            "axes": {
                axis: {
                    "label": AXES[axis], "channel": CHANNELS[axis],
                    "min": angles[0], "max": angles[-1], "step": angles.step,
                    "center": CENTERS[axis],
                }
                for axis, angles in ADJUSTMENT_ANGLES.items()
            },
        }

    def drive(self, action):
        if not isinstance(action, str) or action not in ACTIONS:
            return {"error": "无效的行驶指令。"}, 400
        try:
            if not self.motor.command(action):
                return {"error": "车轮正在执行上一条指令。"}, 409
        except (OSError, subprocess.SubprocessError):
            LOGGER.exception("电机指令执行失败")
            return {"error": "电机指令执行失败。"}, 503
        return {"action": action, "label": ACTIONS[action]}, 200

    def pose(self, action):
        return self.gimbal.command(action)

    def close(self):
        try:
            self.motor.close()
        finally:
            self.gimbal.close()
