#!/usr/bin/env python3
import RPi.GPIO as GPIO

SPD_STRAIGHT = 40
SPD_TURN     = 50
SPD_SEARCH   = 80
MIN_DRIVE    = 22

AIN1, AIN2, BIN1, BIN2 = 22, 27, 25, 24
PWMA, PWMB = 18, 23

_pwm_L = None
_pwm_R = None

def init():
    global _pwm_L, _pwm_R
    GPIO.setmode(GPIO.BCM)
    GPIO.setwarnings(False)
    for p in (AIN1, AIN2, BIN1, BIN2, PWMA, PWMB):
        GPIO.setup(p, GPIO.OUT, initial=GPIO.LOW)
    _pwm_L = GPIO.PWM(PWMA, 1000)
    _pwm_R = GPIO.PWM(PWMB, 1000)
    _pwm_L.start(0)
    _pwm_R.start(0)

def set_motor(l_duty, r_duty):
    l_duty = max(-100, min(100, l_duty))
    r_duty = max(-100, min(100, r_duty))
    if l_duty > 0 and l_duty < MIN_DRIVE: l_duty = MIN_DRIVE
    if l_duty < 0 and l_duty > -MIN_DRIVE: l_duty = -MIN_DRIVE
    if r_duty > 0 and r_duty < MIN_DRIVE: r_duty = MIN_DRIVE
    if r_duty < 0 and r_duty > -MIN_DRIVE: r_duty = -MIN_DRIVE
    _pwm_L.ChangeDutyCycle(0)
    _pwm_R.ChangeDutyCycle(0)
    GPIO.output(AIN1, l_duty > 0)
    GPIO.output(AIN2, l_duty < 0)
    GPIO.output(BIN1, r_duty > 0)
    GPIO.output(BIN2, r_duty < 0)
    _pwm_L.ChangeDutyCycle(abs(l_duty))
    _pwm_R.ChangeDutyCycle(abs(r_duty))

def stop():
    _pwm_L.ChangeDutyCycle(0)
    _pwm_R.ChangeDutyCycle(0)

def cleanup():
    stop()
    try:
        _pwm_L.stop()
        _pwm_R.stop()
    except Exception:
        pass
    GPIO.cleanup()