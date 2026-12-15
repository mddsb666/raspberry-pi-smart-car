"""任务19：默认只转动探头，实车模式需明确指定安装方向。"""
import argparse
import signal
import statistics
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVO = ROOT / "task25/servo_angle"


def point(angle):
    print(f"探头目标 {angle}°", flush=True)
    subprocess.run([SERVO, "set-wide", "12", str(angle)], check=True, timeout=12)
    time.sleep(0.35)


def measure():
    values = []
    with subprocess.Popen(["timeout", "3s", ROOT / "build/measure", "raw"], stdout=subprocess.PIPE,
                          text=True, encoding="utf-8") as proc:
        try:
            for _ in range(5):
                line = proc.stdout.readline().strip()
                if not line.startswith("距离："):
                    print(line or "测距中断")
                    if values and min(values) < 35:
                        print("已检测到近距离读数，保留停车判断")
                        return []
                    return None
                value = float(line.split("：")[1].split()[0])
                if not 2 <= value <= 400:
                    return None
                values.append(value)
        finally:
            if proc.poll() is None:
                proc.terminate()
    print("读数", values, "中值", statistics.median(values), "厘米", flush=True)
    return values


def side_measure(angle):
    values = measure()
    if values is None:
        print(f"{angle}°侧向测距失败，保持静止，原位重测一次", flush=True)
        time.sleep(0.3)
        values = measure()
        if values is None:
            print(f"{angle}°重测失败，本轮停车")
    return values


def classify(values):
    if not values or min(values) < 10:
        return "停车"
    if min(values) >= 30:
        return "前进"
    if max(values) < 30:
        return "扫描"
    return "复测"


def front_check(min_clearance=10):
    values = measure()
    state = classify(values) if values and min(values) >= min_clearance else "停车"
    if state == "复测":
        print("跨过30厘米阈值，保持静止复测")
        time.sleep(0.2)
        values = measure()
        state = classify(values) if values and min(values) >= min_clearance else "停车"
    return "停车" if state == "复测" else state


def choose(a, b):
    if not a or not b or min(a + b) < 10:
        return "停车"
    low_a, low_b = min(a), min(b)
    print(f"两侧最小距离 30° {low_a:.2f} 厘米，120° {low_b:.2f} 厘米")
    if max(low_a, low_b) < 35:
        print("两侧空间不足")
        return "停车"
    if abs(low_a - low_b) < 5 and min(low_a, low_b) < 45:
        print("两侧距离接近且余量不足")
        return "停车"
    return "30" if min(a) > min(b) else "120"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--drive", action="store_true")
    parser.add_argument("--side45", choices=["left", "right"], help="45度实测方向")
    parser.add_argument("--seconds", type=int, default=20)
    args = parser.parse_args()
    if args.drive and not args.side45:
        parser.error("实车模式需要先确认45度的实际方向")
    if not 1 <= args.seconds <= 60:
        parser.error("测试时长应为1到60秒")
    other = "right" if args.side45 == "left" else "left"
    deadline = time.monotonic() + args.seconds
    turns = 0
    try:
        point(75)
        while time.monotonic() < deadline:
            action = front_check()
            if not args.drive or action == "扫描":
                point(30)
                a = side_measure(30)
                point(120)
                b = side_measure(120)
                point(75)
                if action == "扫描":
                    action = choose(a, b)
                    if args.drive and action.isdigit() and front_check(20 if (args.side45 if action == "30" else other) == "right" else 10) != "扫描":
                        print("回中复测未满足转向条件，向右前转要求至少20厘米")
                        action = "停车"
            print("判断", action if not action.isdigit() else "向" + action + "度一侧转向", flush=True)
            if not args.drive or action == "停车":
                break
            if action == "前进":
                mode, power, ms = "forward", 25, 150
                turns = 0
            else:
                if turns >= 2:
                    print("连续转向两次仍有障碍，停车")
                    break
                turns += 1
                mode = args.side45 if action == "30" else other
                power, ms = 40, 200 if mode == "right" else 350
            if time.monotonic() + ms / 1000 + 0.2 >= deadline:
                print("剩余时间不足，停车")
                break
            driver = "task19/right_arc" if mode == "right" else "task12/drive"
            subprocess.run([ROOT / driver, mode, str(power), str(ms)], check=True)
            time.sleep(0.2)
    finally:
        subprocess.run([SERVO, "off", "12"], timeout=3, check=True)


def stop(*_):
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGHUP, stop)
    signal.signal(signal.SIGTERM, stop)
    try:
        main()
    except subprocess.TimeoutExpired as exc:
        raise SystemExit(f"探头控制超时（{exc.timeout}秒），已中止避障，请检查探头是否卡住。")
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"硬件命令失败，已中止避障，退出码 {exc.returncode}")
    except KeyboardInterrupt:
        print("已中止")
