"""实时双轴摄像头云台控制（PCA9685 I2C 直驱，支持鼠标平滑转动与空闲自动断电）。"""

import os
import threading
import time

I2C_DEVICE = "/dev/i2c-1"
PCA9685_ADDR = 0x40
PCA9685_FREQ = 50
I2C_SLAVE = 0x0703

MODE1 = 0x00
PRESCALE = 0xFE
LED0_ON_L = 0x06

DEFAULT_PAN_CHANNEL = 13
DEFAULT_TILT_CHANNEL = 14
DEFAULT_PAN_CENTER = 80.0
DEFAULT_TILT_CENTER = 10.0
DEFAULT_PAN_RANGE = (10.0, 150.0)
DEFAULT_TILT_RANGE = (0.0, 50.0)


def angle_to_ticks(angle):
    """与 task20/servo_test.c 保持完全一致的标称角度脉宽换算。"""
    clamped = max(0.0, min(180.0, float(angle)))
    pulse_ms = 0.5 + clamped / 90.0
    return int(pulse_ms * PCA9685_FREQ * 4096.0 / 1000.0 + 0.5)


class PCA9685Driver:
    """零第三方依赖的 Linux /dev/i2c-1 PCA9685 驱动，兼容 task25/26 的 flock 排他锁。"""

    def __init__(self, device=I2C_DEVICE, address=PCA9685_ADDR, freq=PCA9685_FREQ):
        if os.name != "posix":
            raise OSError("PCA9685 I2C 驱动仅支持树莓派 Linux 环境")
        import fcntl

        self._fcntl = fcntl
        self._fd = os.open(device, os.O_RDWR)
        try:
            fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.ioctl(self._fd, I2C_SLAVE, address)
            self._init_chip(freq)
        except Exception:
            os.close(self._fd)
            self._fd = None
            raise

    def _read_reg8(self, reg):
        os.write(self._fd, bytes((reg,)))
        data = os.read(self._fd, 1)
        if len(data) != 1:
            raise OSError(f"读取 PCA9685 寄存器 0x{reg:02x} 失败")
        return data[0]

    def _write_reg8(self, reg, value):
        os.write(self._fd, bytes((reg, value & 0xFF)))

    def _init_chip(self, freq):
        old_mode = self._read_reg8(MODE1) & 0x7F
        auto_inc = old_mode | 0x20
        self._write_reg8(MODE1, auto_inc)
        prescale = int(25_000_000.0 / (4096.0 * freq) - 0.5)
        sleep_mode = (auto_inc & 0x7F) | 0x10
        wake_mode = auto_inc & 0xEF
        self._write_reg8(MODE1, sleep_mode)
        self._write_reg8(PRESCALE, prescale)
        self._write_reg8(MODE1, wake_mode)
        time.sleep(0.002)
        self._write_reg8(MODE1, wake_mode | 0x80)

    def set_angle(self, channel, angle):
        ticks = angle_to_ticks(angle)
        reg = LED0_ON_L + 4 * int(channel)
        payload = bytes((reg, 0x00, 0x00, ticks & 0xFF, (ticks >> 8) & 0x0F))
        os.write(self._fd, payload)

    def off(self, channel):
        reg = LED0_ON_L + 4 * int(channel) + 3
        state = self._read_reg8(reg)
        self._write_reg8(reg, state | 0x10)

    def close(self, channels=()):
        if self._fd is None:
            return
        try:
            for channel in channels:
                try:
                    self.off(channel)
                except OSError:
                    pass
        finally:
            try:
                self._fcntl.flock(self._fd, self._fcntl.LOCK_UN)
            except OSError:
                pass
            os.close(self._fd)
            self._fd = None


class VirtualGimbalDriver:
    """无硬件演示与单元测试使用的虚拟云台驱动。"""

    def __init__(self):
        self.angles = {}
        self.powered = {}
        self.closed = False

    def set_angle(self, channel, angle):
        self.angles[int(channel)] = float(angle)
        self.powered[int(channel)] = True

    def off(self, channel):
        self.powered[int(channel)] = False

    def close(self, channels=()):
        for ch in channels:
            self.off(ch)
        self.closed = True


class GimbalController:
    """双轴平滑云台控制器：50 Hz 限速插值 + 空闲自动关闭 PWM。"""

    def __init__(
        self,
        driver,
        *,
        pan_channel=DEFAULT_PAN_CHANNEL,
        tilt_channel=DEFAULT_TILT_CHANNEL,
        pan_center=DEFAULT_PAN_CENTER,
        tilt_center=DEFAULT_TILT_CENTER,
        pan_range=DEFAULT_PAN_RANGE,
        tilt_range=DEFAULT_TILT_RANGE,
        reverse_pan=True,
        reverse_tilt=True,
        slew_rate=180.0,
        idle_off_seconds=0.65,
        now=time.monotonic,
    ):
        self.driver = driver
        self.pan_channel = int(pan_channel)
        self.tilt_channel = int(tilt_channel)
        self.pan_min = float(min(pan_range))
        self.pan_max = float(max(pan_range))
        self.tilt_min = float(min(tilt_range))
        self.tilt_max = float(max(tilt_range))
        self.pan_center = self._clamp(pan_center, self.pan_min, self.pan_max)
        self.tilt_center = self._clamp(tilt_center, self.tilt_min, self.tilt_max)
        self.reverse_pan = bool(reverse_pan)
        self.reverse_tilt = bool(reverse_tilt)
        self.slew_rate = max(20.0, float(slew_rate))
        self.idle_off_seconds = max(0.15, float(idle_off_seconds))
        self.now = now

        self._lock = threading.Lock()
        self._event = threading.Event()
        self._stop = threading.Event()
        self._pan = self.pan_center
        self._tilt = self.tilt_center
        self._target_pan = self.pan_center
        self._target_tilt = self.tilt_center
        self._powered = False
        self._force_write = False
        self._last_motion = 0.0
        self._last_error = None
        self._worker = None

    @staticmethod
    def _clamp(value, low, high):
        return max(low, min(high, float(value)))

    def start(self, center_on_start=False):
        if self.driver is None:
            return
        if center_on_start:
            self.center()
        self._worker = threading.Thread(target=self._loop, name="gimbal-loop", daemon=True)
        self._worker.start()

    @property
    def available(self):
        return self.driver is not None and not self._stop.is_set()

    def set_invert(self, reverse_pan=None, reverse_tilt=None):
        with self._lock:
            if reverse_pan is not None:
                self.reverse_pan = bool(reverse_pan)
            if reverse_tilt is not None:
                self.reverse_tilt = bool(reverse_tilt)
            return self._state_locked()

    def nudge(self, dpan=0.0, dtilt=0.0):
        """按屏幕直观方向微调：dpan > 0 向右看，dtilt > 0 向下看（与屏幕 Y 轴一致）。"""
        if self.driver is None:
            return self.state()
        with self._lock:
            pan_sign = 1.0 if self.reverse_pan else -1.0
            tilt_sign = 1.0 if self.reverse_tilt else -1.0
            self._target_pan = self._clamp(
                self._target_pan + float(dpan) * pan_sign, self.pan_min, self.pan_max
            )
            self._target_tilt = self._clamp(
                self._target_tilt + float(dtilt) * tilt_sign, self.tilt_min, self.tilt_max
            )
            self._last_motion = self.now()
            self._event.set()
            return self._state_locked()

    def set_angles(self, pan=None, tilt=None):
        if self.driver is None:
            return self.state()
        with self._lock:
            if pan is not None:
                self._target_pan = self._clamp(pan, self.pan_min, self.pan_max)
            if tilt is not None:
                self._target_tilt = self._clamp(tilt, self.tilt_min, self.tilt_max)
            self._last_motion = self.now()
            self._event.set()
            return self._state_locked()

    def center(self):
        if self.driver is None:
            return self.state()
        with self._lock:
            self._target_pan = self.pan_center
            self._target_tilt = self.tilt_center
            self._force_write = True
            self._last_motion = self.now()
            self._event.set()
            return self._state_locked()

    def _state_locked(self):
        return {
            "available": self.driver is not None,
            "pan": round(self._pan, 1),
            "tilt": round(self._tilt, 1),
            "target_pan": round(self._target_pan, 1),
            "target_tilt": round(self._target_tilt, 1),
            "pan_min": round(self.pan_min, 1),
            "pan_max": round(self.pan_max, 1),
            "pan_center": round(self.pan_center, 1),
            "tilt_min": round(self.tilt_min, 1),
            "tilt_max": round(self.tilt_max, 1),
            "tilt_center": round(self.tilt_center, 1),
            "pan_channel": self.pan_channel,
            "tilt_channel": self.tilt_channel,
            "reverse_pan": self.reverse_pan,
            "reverse_tilt": self.reverse_tilt,
            "active": self._powered,
            "error": self._last_error,
        }

    def state(self):
        with self._lock:
            return self._state_locked()

    def step(self, dt):
        """推进一次插值步进（也便于单测同步验证）。"""
        if self.driver is None:
            return
        max_delta = self.slew_rate * max(0.005, float(dt))
        write_pan = None
        write_tilt = None
        turn_off = False
        now = self.now()
        with self._lock:
            dpan = self._target_pan - self._pan
            dtilt = self._target_tilt - self._tilt
            moved = False
            if self._force_write:
                self._force_write = False
                write_pan = self._pan
                write_tilt = self._tilt
                moved = True
            if abs(dpan) > 0.05:
                step_p = max(-max_delta, min(max_delta, dpan))
                self._pan += step_p
                write_pan = self._pan
                moved = True
            if abs(dtilt) > 0.05:
                step_t = max(-max_delta, min(max_delta, dtilt))
                self._tilt += step_t
                write_tilt = self._tilt
                moved = True
            if moved:
                self._powered = True
                self._last_motion = now
            elif self._powered and now - self._last_motion >= self.idle_off_seconds:
                self._powered = False
                turn_off = True

        try:
            if write_pan is not None:
                self.driver.set_angle(self.pan_channel, write_pan)
            if write_tilt is not None:
                self.driver.set_angle(self.tilt_channel, write_tilt)
            if turn_off:
                self.driver.off(self.pan_channel)
                self.driver.off(self.tilt_channel)
            if write_pan is not None or write_tilt is not None or turn_off:
                with self._lock:
                    self._last_error = None
        except OSError as error:
            with self._lock:
                self._last_error = str(error)

    def _loop(self):
        interval = 0.02
        last = self.now()
        while not self._stop.is_set():
            with self._lock:
                busy = (
                    self._powered
                    or self._force_write
                    or abs(self._target_pan - self._pan) > 0.05
                    or abs(self._target_tilt - self._tilt) > 0.05
                )
            if not busy:
                self._event.wait(timeout=0.1)
                self._event.clear()
                last = self.now()
                continue
            current = self.now()
            dt = min(0.1, max(0.005, current - last))
            last = current
            self.step(dt)
            self._stop.wait(interval)

    def close(self):
        self._stop.set()
        self._event.set()
        if self._worker is not None:
            self._worker.join(timeout=1.0)
            self._worker = None
        if self.driver is not None:
            self.driver.close((self.pan_channel, self.tilt_channel))
            with self._lock:
                self._powered = False


def self_test():
    class Clock:
        def __init__(self):
            self.t = 0.0

        def __call__(self):
            return self.t

    clock = Clock()
    driver = VirtualGimbalDriver()
    gimbal = GimbalController(driver, now=clock, slew_rate=100.0, idle_off_seconds=0.5)
    assert angle_to_ticks(0) == 102
    assert angle_to_ticks(90) == 307
    assert angle_to_ticks(180) == 512

    gimbal.nudge(15.0, 10.0)
    assert gimbal.state()["target_pan"] == 95.0
    assert gimbal.state()["target_tilt"] == 20.0
    for _ in range(10):
        clock.t += 0.02
        gimbal.step(0.02)
    assert abs(gimbal.state()["pan"] - 95.0) < 0.2
    assert abs(gimbal.state()["tilt"] - 20.0) < 0.2
    assert driver.powered[13] is True and driver.powered[14] is True

    clock.t += 0.6
    gimbal.step(0.02)
    assert driver.powered[13] is False and driver.powered[14] is False

    gimbal.nudge(-999.0, -999.0)
    assert gimbal.state()["target_pan"] == DEFAULT_PAN_RANGE[0]
    assert gimbal.state()["target_tilt"] == DEFAULT_TILT_RANGE[0]
    gimbal.center()
    assert gimbal.state()["target_pan"] == DEFAULT_PAN_CENTER
    assert gimbal.state()["target_tilt"] == DEFAULT_TILT_CENTER
    gimbal.close()
    assert driver.closed is True
    print("云台控制自测通过")


if __name__ == "__main__":
    self_test()
