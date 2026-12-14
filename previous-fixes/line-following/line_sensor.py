#!/usr/bin/env python3
"""三路红外循迹探头读取模块。

依赖外部已调用 GPIO.setmode(GPIO.BCM)（由 motor.init() 完成）。
多次采样投票消抖，输出 0/1；invert 可适配不同极性的模块。
"""
import time
import RPi.GPIO as GPIO

PIN_L, PIN_M, PIN_R = 26, 19, 13
DEFAULT_SAMPLES = 3
DEFAULT_INTERVAL_MS = 1
DEFAULT_INVERT = False


class LineSensor:
    def __init__(self, pin_l=PIN_L, pin_m=PIN_M, pin_r=PIN_R,
                 samples=DEFAULT_SAMPLES, interval_ms=DEFAULT_INTERVAL_MS,
                 invert=DEFAULT_INVERT):
        self.pin_l = pin_l
        self.pin_m = pin_m
        self.pin_r = pin_r
        self.samples = max(1, samples)
        self.interval = interval_ms / 1000.0
        self.invert = invert
        self.l_raw = 0
        self.m_raw = 0
        self.r_raw = 0
        for p in (pin_l, pin_m, pin_r):
            GPIO.setup(p, GPIO.IN, pull_up_down=GPIO.PUD_UP)

    def read(self):
        # 连续采样 samples 次，多数投票返回 (l, m, r)
        lc = mc = rc = 0
        for _ in range(self.samples):
            if GPIO.input(self.pin_l):
                lc += 1
            if GPIO.input(self.pin_m):
                mc += 1
            if GPIO.input(self.pin_r):
                rc += 1
            time.sleep(self.interval)
        half = self.samples / 2.0
        l = 1 if lc > half else 0
        m = 1 if mc > half else 0
        r = 1 if rc > half else 0
        if self.invert:
            l, m, r = 1 - l, 1 - m, 1 - r
        self.l_raw, self.m_raw, self.r_raw = l, m, r
        return l, m, r