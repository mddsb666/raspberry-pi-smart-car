#!/usr/bin/env python3
"""传感器诊断模式 - 不驱动电机。

复用 LineSensor 读取逻辑，单行刷新显示三探头实时读数。
"""
import sys
import time
import RPi.GPIO as GPIO
from line_sensor import LineSensor

GPIO.setmode(GPIO.BCM)
GPIO.setwarnings(False)

sensor = LineSensor()

print("=" * 60)
print("传感器诊断模式 - 不驱动电机")
print("=" * 60)
print("请按以下步骤操作，观察读数变化：")
print("  1. 三个探头都悬空（朝向空气）→ 应该都是同一值（底色）")
print("  2. 把中间探头压在黑线上     → M 应该变化")
print("  3. 把车整体左移，线压到右探头 → R 应该变化")
print("  4. 把车整体右移，线压到左探头 → L 应该变化")
print()
print("判断规则：")
print("  - 压黑线时数值变大 → 黑=1（高电平），SENSOR_INVERT=False")
print("  - 压黑线时数值变小 → 黑=0（低电平），SENSOR_INVERT=True")
print()
print("目标直行状态（夹线法）：L=白底值，R=白底值")
print("=" * 60)
print()
print("L  M  R  | L极性 M极性 R极性")
print("-" * 40)

try:
    while True:
        l, m, r = sensor.read()
        lp = "黑" if l == 1 else "白"
        mp = "黑" if m == 1 else "白"
        rp = "黑" if r == 1 else "白"
        sys.stdout.write(
            "\r {l}  {m}  {r}  |  L={lp}  M={mp}  R={rp}    ".format(
                l=l, m=m, r=r, lp=lp, mp=mp, rp=rp))
        sys.stdout.flush()
        time.sleep(0.1)
except (KeyboardInterrupt, SystemExit):
    pass
finally:
    GPIO.cleanup()
    print()
    print("诊断结束")