#!/usr/bin/env python3
import math
import signal
import threading
import time
from flask import Flask, render_template, request, jsonify
import RPi.GPIO as GPIO

# BCM 编号，与课程 C 程序的 wiringPi 1～6 引脚对应。
AIN1, AIN2, BIN1, BIN2 = 22, 27, 25, 24
PWMA, PWMB = 18, 23
COMMAND_TIMEOUT = 0.7
lock = threading.RLock()
shutdown = threading.Event()
last_command = time.monotonic()
GPIO.setmode(GPIO.BCM)
GPIO.setwarnings(False)
for pin in (AIN1, AIN2, BIN1, BIN2, PWMA, PWMB):
    GPIO.setup(pin, GPIO.OUT, initial=GPIO.LOW)
pwm_L = GPIO.PWM(PWMA, 1000)
pwm_R = GPIO.PWM(PWMB, 1000)
pwm_L.start(0)
pwm_R.start(0)

def drive(left, right, refresh=True):
    global last_command
    with lock:
        left = max(-100, min(100, left))
        right = max(-100, min(100, right))
        pwm_L.ChangeDutyCycle(0)
        pwm_R.ChangeDutyCycle(0)
        GPIO.output(AIN1, left > 0)
        GPIO.output(AIN2, left < 0)
        GPIO.output(BIN1, right > 0)
        GPIO.output(BIN2, right < 0)
        pwm_L.ChangeDutyCycle(abs(left))
        pwm_R.ChangeDutyCycle(abs(right))
        if refresh:
            last_command = time.monotonic()

def watchdog():
    while not shutdown.wait(0.05):
        with lock:
            if time.monotonic() - last_command > COMMAND_TIMEOUT:
                drive(0, 0, refresh=False)

watcher = threading.Thread(target=watchdog, daemon=True)
watcher.start()
app = Flask(__name__)

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/cmd/<direction>')
def cmd(direction):
    commands = {'fwd': (30,30), 'bwd': (-30,-30), 'left': (-25,25),
                'right': (25,-25), 'stop': (0,0)}
    if direction not in commands:
        drive(0,0)
        return jsonify(error='无效方向，已停车'), 400
    drive(*commands[direction])
    return jsonify(status='ok')

@app.route('/joystick', methods=['POST'])
def joystick():
    data = request.get_json(silent=True)
    try:
        x, y, speed = (float(data[k]) for k in ('x','y','speed'))
        if not all(math.isfinite(v) for v in (x,y,speed)):
            raise ValueError()
        if not (-1 <= x <= 1 and -1 <= y <= 1 and 0 <= speed <= 100):
            raise ValueError()
    except (TypeError, KeyError, ValueError, OverflowError):
        drive(0,0)
        return jsonify(error='控制参数无效，已停车'), 400
    drive(y*speed*(1-0.5*x), y*speed*(1+0.5*x))
    return jsonify(status='ok')

def stop_signal(signum, frame):
    raise SystemExit(0)

if __name__ == '__main__':
    signal.signal(signal.SIGTERM, stop_signal)
    signal.signal(signal.SIGINT, stop_signal)
    try:
        app.run(host='0.0.0.0', port=5000, use_reloader=False)
    finally:
        shutdown.set()
        watcher.join(timeout=1)
        with lock:
            drive(0,0,refresh=False)
            pwm_L.stop()
            pwm_R.stop()
            del pwm_L, pwm_R
            GPIO.cleanup()
