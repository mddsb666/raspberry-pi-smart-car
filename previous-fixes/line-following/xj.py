#!/usr/bin/env python3
import threading
import signal
import RPi.GPIO as GPIO
import time
import os, sys

# ====== 可调参数 ======
KP = 45
KI = 0.02
KD = 8
TURN_SPEED = 80                # 失线旋转速度
LOOP_MS    = 0.1                    # 主循环 1 ms
# 误差 -4 ~ 4 → 基速（直线 90%，大弯 40%）
SPEED_LUT  = [40, 50, 70, 75, 100, 75, 70, 50, 40]
# =====================

GPIO.setmode(GPIO.BCM)
GPIO.setwarnings(False)

# ====== 电机引脚 ======
AIN1, AIN2, BIN1, BIN2 = 22, 27, 25, 24
PWMA, PWMB = 18, 23
for p in (AIN1, AIN2, BIN1, BIN2, PWMA, PWMB):
    GPIO.setup(p, GPIO.OUT, initial=GPIO.LOW)
pwm_L = GPIO.PWM(PWMA, 1000)
pwm_R = GPIO.PWM(PWMB, 1000)
pwm_L.start(0)
pwm_R.start(0)

# ====== 探头引脚 ======
IR_L, IR_M, IR_R = 13, 19, 26
for ir in (IR_L, IR_M, IR_R):
    GPIO.setup(ir, GPIO.IN, pull_up_down=GPIO.PUD_UP)

# ====== 全局共享变量（线程安全） ======
l_raw = m_raw = r_raw = 1          # 原始探头值
l_flt = m_flt = r_flt = 1.0        # 滤波后浮点值
ALPHA = 0.6                        # 指数平滑系数
last_error = 0
intg       = 0
memory     = 1                     # 丢线记忆方向（1/-1）

lock = threading.Lock()

# ====== 滤波 + 中断回调 ======
def smooth(new, old):
    return ALPHA * new + (1 - ALPHA) * old

def _edge(pin):
    global l_raw, m_raw, r_raw, l_flt, m_flt, r_flt
    val = GPIO.input(pin)
    with lock:
        if pin == IR_L:
            l_raw = val
            l_flt = smooth(val, l_flt)
        elif pin == IR_M:
            m_raw = val
            m_flt = smooth(val, m_flt)
        elif pin == IR_R:
            r_raw = val
            r_flt = smooth(val, r_flt)

# 注册中断
for p in (IR_L, IR_M, IR_R):
    GPIO.add_event_detect(p, GPIO.BOTH, callback=_edge, bouncetime=1)

# ====== 电机驱动 ======
def set_motor(l_duty, r_duty):
    # 方向由正负号决定，占空比使用绝对值。
    l_duty = max(-100, min(100, l_duty))
    r_duty = max(-100, min(100, r_duty))
    pwm_L.ChangeDutyCycle(0)
    pwm_R.ChangeDutyCycle(0)
    GPIO.output(AIN1, l_duty > 0)
    GPIO.output(AIN2, l_duty < 0)
    GPIO.output(BIN1, r_duty > 0)
    GPIO.output(BIN2, r_duty < 0)
    pwm_L.ChangeDutyCycle(abs(l_duty))
    pwm_R.ChangeDutyCycle(abs(r_duty))


# ====== PID 计算 ======
def get_error(l, m, r):
    # 阈值 0.5 把滤波后浮点转 0/1
    l = 1 if l < 0.5 else 0
    m = 1 if m < 0.5 else 0
    r = 1 if r < 0.5 else 0
    # 权重映射
    if   l == 0 and m == 1 and r == 1: return -2
    elif l == 0 and m == 0 and r == 1: return -1
    elif l == 1 and m == 0 and r == 1: return  0
    elif l == 1 and m == 0 and r == 0: return  1
    elif l == 1 and m == 1 and r == 0: return  2
    elif l == 0 and r == 0:            return  0
    else:                              return 99   # 丢线

def pid_speed(error):
    global last_error, intg, memory
    if error == 99:
        # 丢线：按记忆方向旋转
        left  = -TURN_SPEED * memory
        right =  TURN_SPEED * memory
        return left, right
    # 正常 PID
    prop = error
    intg += error
    intg = max(-30, min(30, intg))
    diff = error - last_error
    turn = KP * prop + KI * intg + KD * diff
    if abs(last_error) >= 2 and abs(error) <= 1:
        turn += 25 * (-error)  # 额外 15% 差速，方向与误差相反
    last_error = error
    memory = 1 if error >= 0 else -1          # 更新记忆
    base = SPEED_LUT[error + 4]
    # 出弯后 error 从 ±2 迅速回到 0，此时再给它一个回正脉冲

    left = base - turn * 1.5  # 放大 50 %
    right = base + turn * 1.5
    return left, right

# ================= 调试输出（仅增加，不改动原算法） =================
PRINT_MS = 200          # 每 200 ms 打印一次
_last_print = 0

def debug_print():
    global _last_print
    t = time.time() * 1000
    if t - _last_print < PRINT_MS:
        return
    _last_print = t

    with lock:
        l, m, r = l_flt, m_flt, r_flt
    err = get_error(l, m, r)

    # 计算 PID 三项，仅用于显示
    if err == 99:
        p = i = d = turn = 0.0
    else:
        p = KP * err
        i = KI * intg
        d = KD * (err - last_error)
        turn = p + i + d

    base = SPEED_LUT[err + 4] if err != 99 else 0
    left  = base - turn if err != 99 else -TURN_SPEED * memory
    right = base + turn if err != 99 else  TURN_SPEED * memory

    # 光标回到行首覆盖旧内容，保持单行刷新
    sys.stdout.write("\r")
    sys.stdout.write(
        f"L:{l_raw}/{l_flt:.2f}  "
        f"M:{m_raw}/{m_flt:.2f}  "
        f"R:{r_raw}/{r_flt:.2f}  "
        f"err={err:2d}  "
        f"P={p:6.1f}  I={i:6.2f}  D={d:6.1f}  "
        f"turn={turn:6.1f}  "
        f"L/R={left:5.1f}/{right:5.1f}"
    )
    sys.stdout.flush()

# ====== 主循环 ======
def main():
    global pwm_L, pwm_R
    try:
        while True:
            with lock:
                l, m, r = l_flt, m_flt, r_flt
            err = get_error(l, m, r)
            l_spd, r_spd = pid_speed(err)
            set_motor(l_spd, r_spd)
            time.sleep(LOOP_MS / 1000)
    except KeyboardInterrupt:
        pass
    finally:
        set_motor(0, 0)
        pwm_L.stop()
        pwm_R.stop()
        del pwm_L, pwm_R
        GPIO.cleanup()
        print()  # 换行退出

def stop_signal(signum, frame):
    raise SystemExit(0)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop_signal)
    signal.signal(signal.SIGINT, stop_signal)
    main()