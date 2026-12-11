"""课程里已经验证过的电机引脚。左右速度用正负号表示方向。"""

import time


FRAME_TIMEOUT = 0.5


class Motors:
    """BCM 编号与任务 12 的 WiringPi 1～6 一致。

    左侧正转是 AIN1 高、AIN2 低，右侧正转是 BIN1 高、BIN2 低。
    速度被限制在 40% 以内，和 task12/drive.c 的占空比上限相同。
    """

    AIN1, AIN2, BIN1, BIN2 = 22, 27, 25, 24
    PWMA, PWMB = 18, 23
    TRIG, ECHO = 20, 21
    LIMIT = 40

    def __init__(self):
        try:
            import RPi.GPIO as GPIO
        except ImportError as error:
            raise SystemExit("需要在树莓派上安装 python3-rpi.gpio。") from error
        self.GPIO = GPIO
        self._closed = False
        self._range = False
        GPIO.setmode(GPIO.BCM)
        GPIO.setwarnings(False)
        for pin in (self.AIN1, self.AIN2, self.BIN1, self.BIN2, self.PWMA, self.PWMB):
            GPIO.setup(pin, GPIO.OUT, initial=GPIO.LOW)
        self.pwm_a = GPIO.PWM(self.PWMA, 1000)
        self.pwm_b = GPIO.PWM(self.PWMB, 1000)
        self.pwm_a.start(0)
        self.pwm_b.start(0)
        self._applied = None

    def set_signed(self, left, right):
        left = max(-self.LIMIT, min(self.LIMIT, int(round(left))))
        right = max(-self.LIMIT, min(self.LIMIT, int(round(right))))
        if (left, right) == self._applied:
            return
        prev_left, prev_right = (0, 0) if self._applied is None else self._applied
        left_dir_changed = self._applied is None or (left > 0) != (prev_left > 0) or (left < 0) != (prev_left < 0)
        right_dir_changed = self._applied is None or (right > 0) != (prev_right > 0) or (right < 0) != (prev_right < 0)
        gpio = self.GPIO
        if left_dir_changed:
            self.pwm_a.ChangeDutyCycle(0)
            gpio.output(self.AIN1, left > 0)
            gpio.output(self.AIN2, left < 0)
        if right_dir_changed:
            self.pwm_b.ChangeDutyCycle(0)
            gpio.output(self.BIN1, right > 0)
            gpio.output(self.BIN2, right < 0)
        self.pwm_a.ChangeDutyCycle(abs(left))
        self.pwm_b.ChangeDutyCycle(abs(right))
        self._applied = (left, right)

    def stop(self):
        self.set_signed(0, 0)

    def enable_range(self):
        """超声波 Trig、Echo 为 BCM 20、21，对应任务 17 的 WiringPi 28、29。"""
        gpio = self.GPIO
        gpio.setup(self.TRIG, gpio.OUT, initial=gpio.LOW)
        gpio.setup(self.ECHO, gpio.IN)
        self._range = True

    def read_distance_cm(self):
        """有回波时返回厘米。超时返回 None，不把超时当成障碍物。"""
        if not self._range:
            raise RuntimeError("超声波未启用")
        gpio = self.GPIO
        gpio.output(self.TRIG, gpio.LOW)
        time.sleep(0.000002)
        gpio.output(self.TRIG, gpio.HIGH)
        time.sleep(0.000010)
        gpio.output(self.TRIG, gpio.LOW)

        deadline = time.monotonic() + 0.03
        while gpio.input(self.ECHO) == gpio.LOW:
            if time.monotonic() >= deadline:
                return None
        start = time.monotonic()
        deadline = start + 0.03
        while gpio.input(self.ECHO) == gpio.HIGH:
            if time.monotonic() >= deadline:
                return None
        return (time.monotonic() - start) * 1_000_000 * 0.017

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self.stop()
            self.pwm_a.stop()
            self.pwm_b.stop()
        finally:
            # rpi-lgpio 会再次停止正被释放的 PWM 对象，此时 GPIO 句柄须仍然有效。
            self.pwm_a = self.pwm_b = None
            self.GPIO.cleanup()
