#!/usr/bin/env python3
import time
import sys
import motor as M

M.init()

def run(name, l_spd, r_spd, secs):
    print("\n>>> {} <<<".format(name))
    print("  左轮={}  右轮={}  持续 {} 秒".format(l_spd, r_spd, secs))
    sys.stdout.flush()
    M.stop()
    time.sleep(1)
    M.set_motor(l_spd, r_spd)
    time.sleep(secs)
    M.stop()

print("=" * 60)
print("速度测试  直行{} 转弯{} MIN_DRIVE{}".format(M.SPD_STRAIGHT, M.SPD_TURN, M.MIN_DRIVE))
print("=" * 60)
print("每个动作 2 秒，中间停 1 秒。")
print("请架空车轮，或把车放在空旷平整地面。")
print("观察并记住：")
print("  - 直行时车是否真的前进")
print("  - 左转时车头是否向左偏")
print("  - 右转时车头是否向右偏")
print("  - 哪个轮子不转（说明占空比低于死区）")
print("=" * 60)

try:
    input("回车开始测试...")
    run("直行",    M.SPD_STRAIGHT,  M.SPD_STRAIGHT, 2)
    run("左转(单边制动)", 0,             M.SPD_TURN,     2)
    run("右转(单边制动)", M.SPD_TURN,    0,              2)
    run("后退",    -M.SPD_STRAIGHT, -M.SPD_STRAIGHT, 2)
except (KeyboardInterrupt, SystemExit):
    pass
finally:
    M.cleanup()
    print("\n测试结束")