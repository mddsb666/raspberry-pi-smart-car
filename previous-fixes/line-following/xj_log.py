#!/usr/bin/env python3
import signal
import time
import os
from collections import deque
import motor as M
from line_sensor import LineSensor

# ====== 可调参数 ======
LOOP_MS = 0.1                # 主循环周期 ms

# 间歇驱动：跑一下停一下，降速但电机能转
DRIVE_MS   = 200             # 每次直行驱动
TURN_MS    = 80              # 每次转弯驱动（短，避免一把转过头）
PAUSE_MS   = 100             # 每次停顿

# 十字路口防抖
CROSS_DEBOUNCE_MS = 25       # 检测到双黑后延时再确认

# 丢线搜索超时
SEARCH_TIMEOUT_MS = 2000     # 持续丢线超过此值则停车
SEARCH_FWD_MS     = 300      # 前进搜索时长，之后改倒退（应对直角弯冲过头）

# 传感器采样
SENSOR_SAMPLES  = 3          # 每次读取采样次数（多数投票消抖）
SENSOR_INTERVAL = 1          # 单次采样间隔 ms
SENSOR_INVERT   = False      # 极性：False=压黑线返回1，True=压黑线返回0
# =====================================================

M.init()

sensor = LineSensor(samples=SENSOR_SAMPLES, interval_ms=SENSOR_INTERVAL, invert=SENSOR_INVERT)

last_err = 0


def read_probes():
    # 读取三路探头（M 仅记录不参与决策），双黑时延时复测确认（防十字路口误判）
    l, m, r = sensor.read()
    if l == 1 and r == 1:
        time.sleep(CROSS_DEBOUNCE_MS / 1000.0)
        l, m, r = sensor.read()
    return l, r

def get_error(l, r):
    # 夹线法：黑线在两探头之间，压线=1，白底=0
    if   l == 1 and r == 0: return -2   # 左探头压线，车偏右，需左转
    elif l == 0 and r == 1: return  2   # 右探头压线，车偏左，需右转
    elif l == 1 and r == 1: return  3   # 双黑=十字路口，强制直行
    else:                   return  0   # 全白=居中或丢线（主循环用 last_err 判断）

def decide_speed_turn(direction):
    # 原地自转：一轮前进，另一轮反转，转向时不向前蹭
    if direction > 0:
        return M.SPD_TURN, -M.SPD_TURN   # 右转：左进右退
    else:
        return -M.SPD_TURN, M.SPD_TURN   # 左转：左退右进

STATE_DRIVE = 0
STATE_PAUSE = 1
STATE_STOP  = 2

state = STATE_DRIVE
state_start = time.time()
search_start = None

# ================= 日志系统 =================
_log_start = time.time()
_log_file = None
_last_record = 0
_last_state_key = None
HEARTBEAT_MS = 1000

def log_init():
    global _log_file
    log_dir = os.path.expanduser('~/car-course/previous-fixes/line-following/logs')
    os.makedirs(log_dir, exist_ok=True)
    log_name = time.strftime('run_%Y%m%d_%H%M%S.log', time.localtime(_log_start))
    log_path = os.path.join(log_dir, log_name)
    _log_file = open(log_path, 'w', buffering=1)
    header = (
        "# xj_log.py  夹线法（三探头读取，仅 L/R 参与决策）\n"
        "# 间歇驱动 DRIVE={}ms PAUSE={}ms\n"
        "# 直行{} 转弯{} MIN_DRIVE={} 路口防抖{}ms 丢线超时{}ms\n"
        "# 传感器采样{}次间隔{}ms 极性反转={}\n"
        "# 转弯=原地旋转不前进\n"
        "# 时间戳 | L M R | err last | 状态 | L速 R速 | 地形\n"
    ).format(DRIVE_MS, PAUSE_MS, M.SPD_STRAIGHT, M.SPD_TURN, M.MIN_DRIVE,
             CROSS_DEBOUNCE_MS, SEARCH_TIMEOUT_MS,
             SENSOR_SAMPLES, SENSOR_INTERVAL, SENSOR_INVERT)
    _log_file.write(header)
    _log_file.flush()
    return log_path

def log_tick(err, st, l_spd, r_spd, terrain):
    global _last_record, _last_state_key
    t = time.time() - _log_start
    key = (err, st, l_spd, r_spd, terrain)
    is_hb = (t * 1000 - _last_record) >= HEARTBEAT_MS
    if key == _last_state_key and not is_hb:
        return
    _last_state_key = key
    _last_record = t * 1000

    lr, mr, rr = sensor.l_raw, sensor.m_raw, sensor.r_raw

    st_name = {0:"DRIVE",1:"PAUSE",2:"STOP"}.get(st,"?")
    tag = " [HB]" if is_hb else ""
    line = "{t:.3f} | {lr} {mr} {rr} | {err:2d} {le:2d} | {st:5s} | {lspd:.0f} {rspd:.0f} | {tn}{tag}\n".format(
        t=t, lr=lr, mr=mr, rr=rr,
        err=err, le=last_err, st=st_name, lspd=l_spd, rspd=r_spd, tn=terrain, tag=tag)
    _log_file.write(line)
    print("t={t:.2f} L:{lr} M:{mr} R:{rr} e={err:2d} le={le:2d} {st} L:{lspd:.0f} R:{rspd:.0f} {tn}{tag}".format(
        t=t, lr=lr, mr=mr, rr=rr, err=err, le=last_err, st=st_name, lspd=l_spd, rspd=r_spd, tn=terrain, tag=tag))

# ================= 地形实时识别 =================
_hist_lr = deque()
_HIST_WINDOW_S = 1.5
_DB_LOOKBACK_S = 0.4

TERRAIN_STRAIGHT  = "STRAIGHT"
TERRAIN_CURVE_L   = "CURVE_L"
TERRAIN_CURVE_R   = "CURVE_R"
TERRAIN_CORNER_L  = "CORNER_L"
TERRAIN_CORNER_R  = "CORNER_R"
TERRAIN_CROSS     = "CROSS"
TERRAIN_LOST      = "LOST"

def hist_push(t, l, r):
    _hist_lr.append((t, l, r))
    cutoff = t - _HIST_WINDOW_S
    while _hist_lr and _hist_lr[0][0] < cutoff:
        _hist_lr.popleft()

def _classify_doubleblack(now):
    pre = [(l, r) for t, l, r in _hist_lr if now - t <= _DB_LOOKBACK_S]
    left_press  = sum(1 for l, r in pre if l == 1 and r == 0)
    right_press = sum(1 for l, r in pre if l == 0 and r == 1)
    if left_press == 0 and right_press == 0:
        return TERRAIN_CROSS
    if left_press >= right_press:
        return TERRAIN_CORNER_L
    return TERRAIN_CORNER_R

def detect_terrain(err, last_err, now):
    if err == 3:
        return _classify_doubleblack(now)
    if err == -2:
        return TERRAIN_CURVE_L
    if err == 2:
        return TERRAIN_CURVE_R
    if err == 0:
        return TERRAIN_STRAIGHT if last_err == 0 else TERRAIN_LOST
    return TERRAIN_STRAIGHT

# ================= 赛道地图（拓扑事件链） =================
_map_events = []
_map_cur_type = None
_map_cur_start = None

def map_reset():
    global _map_events, _map_cur_type, _map_cur_start
    _map_events = []
    _map_cur_type = None
    _map_cur_start = None

def map_update(terrain, now):
    global _map_cur_type, _map_cur_start
    seg = terrain
    if _map_cur_type is None:
        _map_cur_type = seg
        _map_cur_start = now
    elif seg != _map_cur_type:
        _map_events.append((_map_cur_type, now - _map_cur_start))
        _map_cur_type = seg
        _map_cur_start = now

def map_dump(log_file):
    global _map_cur_type, _map_cur_start
    if _map_cur_type is not None:
        _map_events.append((_map_cur_type, time.time() - _map_cur_start))
        _map_cur_type = None
    if not _map_events:
        print("地图: 无事件")
        return
    merged = []
    for t, d in _map_events:
        if merged and merged[-1][0] == t:
            merged[-1] = (t, merged[-1][1] + d)
        else:
            merged.append([t, d])
    lines = ["\n# ===== 赛道地图（拓扑事件链） ====="]
    total = 0.0
    for t, d in merged:
        total += d
        lines.append("# {t:<8} {d:6.2f}s".format(t=t, d=d))
    lines.append("# 合计 {total:.2f}s {n}段".format(total=total, n=len(merged)))
    summary = "\n".join(lines) + "\n"
    if log_file:
        log_file.write(summary)
        log_file.flush()
    print(summary)

def main():
    global state, state_start, last_err, search_start
    log_path = log_init()
    print("日志: " + log_path)
    print("夹线法（三探头读取，仅 L/R 参与决策）")
    print("转弯原地旋转不前进，低速间歇驱动")
    print("Ctrl+C 停止")
    print("=" * 60)
    map_reset()
    try:
        while True:
            lb, rb = read_probes()
            now = time.time()
            hist_push(now, lb, rb)
            err = get_error(lb, rb)
            terrain = detect_terrain(err, last_err, now)
            elapsed = (now - state_start) * 1000

            tgt_l = tgt_r = 0

            if terrain == TERRAIN_CROSS:
                search_start = None
                tgt_l = tgt_r = M.SPD_STRAIGHT
            elif terrain == TERRAIN_CORNER_L:
                last_err = -2
                search_start = None
                tgt_l, tgt_r = decide_speed_turn(-1)
            elif terrain == TERRAIN_CORNER_R:
                last_err = 2
                search_start = None
                tgt_l, tgt_r = decide_speed_turn(1)
            elif terrain == TERRAIN_CURVE_L:
                last_err = -2
                search_start = None
                tgt_l, tgt_r = decide_speed_turn(-1)
            elif terrain == TERRAIN_CURVE_R:
                last_err = 2
                search_start = None
                tgt_l, tgt_r = decide_speed_turn(1)
            elif terrain == TERRAIN_STRAIGHT:
                search_start = None
                tgt_l = tgt_r = M.SPD_STRAIGHT
            else:
                if search_start is None:
                    search_start = now
                elapsed_search = (now - search_start) * 1000
                if elapsed_search >= SEARCH_TIMEOUT_MS:
                    tgt_l = tgt_r = 0
                elif elapsed_search < SEARCH_FWD_MS:
                    if last_err > 0:
                        tgt_l, tgt_r = M.SPD_SEARCH, 0
                    else:
                        tgt_l, tgt_r = 0, M.SPD_SEARCH
                else:
                    if last_err > 0:
                        tgt_l, tgt_r = 0, -M.SPD_SEARCH
                    else:
                        tgt_l, tgt_r = -M.SPD_SEARCH, 0

            # 间歇驱动
            if tgt_l == 0 and tgt_r == 0:
                M.stop()
                l_spd = r_spd = 0
                if state != STATE_STOP:
                    state = STATE_STOP
                    state_start = now
            else:
                if state == STATE_STOP:
                    state = STATE_DRIVE
                    state_start = now
                    elapsed = 0
                if state == STATE_DRIVE:
                    M.set_motor(tgt_l, tgt_r)
                    l_spd, r_spd = tgt_l, tgt_r
                    turning = (tgt_l * tgt_r) < 0
                    drive_ms = TURN_MS if turning else DRIVE_MS
                    if elapsed >= drive_ms:
                        state = STATE_PAUSE
                        state_start = now
                else:
                    M.stop()
                    l_spd = r_spd = 0
                    if elapsed >= PAUSE_MS:
                        state = STATE_DRIVE
                        state_start = now

            map_update(terrain, now)
            log_tick(err, state, l_spd, r_spd, terrain)
            time.sleep(LOOP_MS / 1000)
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        M.cleanup()
        if _log_file:
            map_dump(_log_file)
            _log_file.close()
        else:
            map_dump(None)
        print()
        print("日志已保存: " + log_path)

def stop_signal(signum, frame):
    raise SystemExit(0)

if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop_signal)
    signal.signal(signal.SIGINT, stop_signal)
    main()