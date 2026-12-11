#!/usr/bin/env python3
"""电脑端：低延迟摄像头窗口，游戏式 WASD 连续行驶 + 鼠标转动云台视角。"""

from collections import deque
import http.client
import json
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from drive_state import EN_LABELS, GEARS, LABELS, MAX_SPEED, DriveKeys, mix_vector
from jpeg_stream import extract, parse_target

PORT = 8090
WINDOW_WIDTH = 1040
WINDOW_HEIGHT = 656
PICTURE_HEIGHT = 584
BOOST_DELTA = 10
MOUSE_SENSITIVITY = 0.20

os.environ.setdefault("SDL_AUDIODRIVER", "dummy")


class Session:
    def __init__(self):
        self.lock = threading.Lock()
        self.frame = None
        self.frame_seq = 0
        self.frame_at = None
        self.frame_stamps = deque(maxlen=30)
        self.throttle = 0.0
        self.steer = 0.0
        self.base_speed = 25
        self.boost = False
        self.action = "stop"
        self.wheel_cmd = (0, 0)
        self.pending_pan = 0.0
        self.pending_tilt = 0.0
        self.pending_center = False
        self.gimbal = {"available": False, "pan": 80.0, "tilt": 10.0}
        self.rtt_ms = None
        self.status_zh = "正在连接小车摄像头…"
        self.status_en = "Connecting..."
        self.link_zh = ""
        self.link_en = ""
        self.drive_reset_counter = 0
        self.quit = False

    def set_frame(self, frame):
        now = time.monotonic()
        with self.lock:
            self.frame = frame
            self.frame_seq += 1
            self.frame_at = now
            self.frame_stamps.append(now)
            self.status_zh = "画面已连接"
            self.status_en = "LIVE"

    def set_status(self, zh, en=None):
        with self.lock:
            self.status_zh = zh
            if en is not None:
                self.status_en = en

    def lose_frame(self):
        with self.lock:
            self.frame = None
            self.frame_at = None
            self.frame_stamps.clear()
            self._stop_drive_locked()
            self.status_zh = "画面已断开，正在重连…"
            self.status_en = "Disconnected, reconnecting..."

    def set_link(self, zh, en=None):
        with self.lock:
            self.link_zh = zh
            if en is not None:
                self.link_en = en

    def _stop_drive_locked(self):
        self.throttle = 0.0
        self.steer = 0.0
        self.boost = False
        self.action = "stop"
        self.wheel_cmd = (0, 0)
        self.drive_reset_counter += 1

    def set_drive(self, throttle, steer, boost=False):
        with self.lock:
            self.throttle = float(throttle)
            self.steer = float(steer)
            self.boost = bool(boost)
            eff = min(MAX_SPEED, self.base_speed + (BOOST_DELTA if self.boost else 0))
            cmd, action = mix_vector(self.throttle, self.steer, eff)
            self.action = action
            self.wheel_cmd = cmd

    def set_base_speed(self, speed):
        with self.lock:
            self.base_speed = max(10, min(MAX_SPEED, int(speed)))
            eff = min(MAX_SPEED, self.base_speed + (BOOST_DELTA if self.boost else 0))
            cmd, action = mix_vector(self.throttle, self.steer, eff)
            self.action = action
            self.wheel_cmd = cmd
            return self.base_speed

    def add_gimbal_delta(self, dpan, dtilt):
        with self.lock:
            self.pending_pan += float(dpan)
            self.pending_tilt += float(dtilt)

    def request_center(self):
        with self.lock:
            self.pending_pan = 0.0
            self.pending_tilt = 0.0
            self.pending_center = True

    def force_stop_from_network(self, zh, en):
        with self.lock:
            self._stop_drive_locked()
            self.link_zh = zh
            self.link_en = en

    def apply_server_reply(self, data, rtt_ms):
        with self.lock:
            self.rtt_ms = rtt_ms
            if isinstance(data, dict):
                drive = data.get("drive")
                if isinstance(drive, dict):
                    self.action = drive.get("action", self.action)
                    self.wheel_cmd = (int(drive.get("left", 0)), int(drive.get("right", 0)))
                gimbal = data.get("gimbal")
                if isinstance(gimbal, dict):
                    self.gimbal = gimbal

    def pop_control_work(self):
        with self.lock:
            self._expire_frame_locked()
            eff = min(MAX_SPEED, self.base_speed + (BOOST_DELTA if self.boost else 0))
            if self.frame is None:
                throttle, steer = 0.0, 0.0
            else:
                throttle, steer = self.throttle, self.steer
            dpan = max(-40.0, min(40.0, self.pending_pan))
            dtilt = max(-40.0, min(40.0, self.pending_tilt))
            self.pending_pan -= dpan
            self.pending_tilt -= dtilt
            center = self.pending_center
            self.pending_center = False
            return throttle, steer, eff, dpan, dtilt, center

    def return_gimbal_delta(self, dpan, dtilt):
        with self.lock:
            self.pending_pan += dpan
            self.pending_tilt += dtilt

    def snapshot(self):
        with self.lock:
            self._expire_frame_locked()
            fps = 0.0
            if len(self.frame_stamps) >= 2:
                span = self.frame_stamps[-1] - self.frame_stamps[0]
                if span > 0:
                    fps = (len(self.frame_stamps) - 1) / span
            return {
                "frame": self.frame,
                "frame_seq": self.frame_seq,
                "fps": fps,
                "rtt_ms": self.rtt_ms,
                "action": self.action,
                "wheel_cmd": self.wheel_cmd,
                "base_speed": self.base_speed,
                "boost": self.boost,
                "gimbal": dict(self.gimbal),
                "status_zh": self.status_zh,
                "status_en": self.status_en,
                "link_zh": self.link_zh,
                "link_en": self.link_en,
                "reset_counter": self.drive_reset_counter,
            }

    def _expire_frame_locked(self):
        if self.frame_at is not None and time.monotonic() - self.frame_at >= 0.8:
            self.frame = None
            self.frame_at = None
            self.frame_stamps.clear()
            self._stop_drive_locked()
            self.status_zh = "没有新画面，已暂停行驶"
            self.status_en = "No fresh frames, stopped"


class KeepAliveClient:
    """复用 HTTP/1.1 长连接与 TCP_NODELAY，显著降低控制抖动与握手开销。"""

    def __init__(self, host, port, timeout=1.0):
        self.host = host
        self.port = int(port)
        self.timeout = float(timeout)
        self._conn = None
        self._lock = threading.Lock()
        self._legacy_drive_only = False

    def _ensure_conn(self):
        if self._conn is None:
            conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
            conn.connect()
            if conn.sock is not None:
                try:
                    conn.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                except OSError:
                    pass
            self._conn = conn
        return self._conn

    def _reset(self):
        if self._conn is not None:
            try:
                self._conn.close()
            except OSError:
                pass
            self._conn = None

    def request_json(self, method, path, payload=None):
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        headers = {"Connection": "keep-alive"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        with self._lock:
            for attempt in range(2):
                started = time.monotonic()
                try:
                    conn = self._ensure_conn()
                    conn.request(method, path, body=body, headers=headers)
                    resp = conn.getresponse()
                    raw = resp.read()
                    rtt_ms = int(round((time.monotonic() - started) * 1000))
                    data = {}
                    if raw:
                        try:
                            data = json.loads(raw.decode("utf-8"))
                        except ValueError:
                            data = {"raw": raw.decode("utf-8", "replace")}
                    return resp.status, data, rtt_ms
                except (http.client.HTTPException, TimeoutError, OSError):
                    self._reset()
                    if attempt == 1:
                        raise

    def send_control(self, throttle, steer, speed, dpan=0.0, dtilt=0.0, center=False):
        if self._legacy_drive_only:
            _, action = mix_vector(throttle, steer, speed)
            if action not in ("forward", "backward", "left", "right", "stop"):
                action = "forward" if throttle > 0 else ("backward" if throttle < 0 else "stop")
            return self._send_legacy_drive(action)
        payload = {"throttle": round(throttle, 2), "steer": round(steer, 2), "speed": int(speed)}
        if center:
            payload["center"] = True
        elif abs(dpan) >= 0.15 or abs(dtilt) >= 0.15:
            payload["dpan"] = round(dpan, 2)
            payload["dtilt"] = round(dtilt, 2)
        status, data, rtt_ms = self.request_json("POST", "/api/control", payload)
        if status == 404:
            self._legacy_drive_only = True
            return self.send_control(throttle, steer, speed)
        return status, data, rtt_ms

    def _send_legacy_drive(self, action):
        with self._lock:
            for attempt in range(2):
                started = time.monotonic()
                try:
                    conn = self._ensure_conn()
                    conn.request("POST", "/drive", body=action.encode("ascii"))
                    resp = conn.getresponse()
                    resp.read()
                    rtt_ms = int(round((time.monotonic() - started) * 1000))
                    return resp.status, {"drive": {"action": action, "left": 0, "right": 0}}, rtt_ms
                except (http.client.HTTPException, TimeoutError, OSError):
                    self._reset()
                    if attempt == 1:
                        raise

    def close(self):
        with self._lock:
            self._reset()


class Sender:
    def __init__(self, client, session, stop_event, view_only):
        self.client = client
        self.session = session
        self.stop_event = stop_event
        self.view_only = view_only
        self.last_drive_key = (0.0, 0.0, 25)
        self.last_drive_at = 0.0

    def send_stop_now(self):
        if self.view_only:
            return
        try:
            self.client.send_control(0.0, 0.0, self.session.base_speed)
        except (http.client.HTTPException, TimeoutError, OSError):
            pass

    def loop(self):
        if self.view_only:
            return
        try:
            status, data, rtt_ms = self.client.request_json("GET", "/api/status")
            if status == 200:
                self.session.apply_server_reply(data, rtt_ms)
                drive = data.get("drive", {})
                if isinstance(drive.get("speed"), int):
                    self.session.set_base_speed(drive["speed"])
        except (http.client.HTTPException, TimeoutError, OSError):
            pass

        while not self.stop_event.is_set():
            throttle, steer, speed, dpan, dtilt, center = self.session.pop_control_work()
            drive_key = (round(throttle, 2), round(steer, 2), int(speed))
            moving = abs(throttle) >= 0.05 or abs(steer) >= 0.05
            now = time.monotonic()
            drive_changed = drive_key != self.last_drive_key
            heartbeat_due = moving and (now - self.last_drive_at >= 0.18)
            has_gimbal = center or abs(dpan) >= 0.15 or abs(dtilt) >= 0.15

            if drive_changed or heartbeat_due or has_gimbal:
                try:
                    status, data, rtt_ms = self.client.send_control(
                        throttle, steer, speed, dpan=dpan, dtilt=dtilt, center=center
                    )
                    if status == 200:
                        self.last_drive_key = drive_key
                        self.last_drive_at = time.monotonic()
                        self.session.apply_server_reply(data, rtt_ms)
                        act = self.session.action
                        self.session.set_link(
                            f"动作：{LABELS.get(act, act)}",
                            f"CMD: {EN_LABELS.get(act, act)}",
                        )
                    elif status == 503:
                        self.last_drive_key = (0.0, 0.0, speed)
                        self.session.force_stop_from_network(
                            "车端无新画面，保持停车", "No car video, stopped"
                        )
                except (http.client.HTTPException, TimeoutError, OSError):
                    self.session.return_gimbal_delta(dpan, dtilt)
                    self.last_drive_key = (0.0, 0.0, speed)
                    self.session.force_stop_from_network(
                        "指令发送失败，小车将自动停车", "Send failed, car auto-stops"
                    )
            self.stop_event.wait(0.03)


def read_frames(stream_url, session, stop_event):
    import cv2
    import numpy as np

    buffer = b""
    while not stop_event.is_set():
        try:
            request = urllib.request.Request(stream_url, headers={"User-Agent": "car-desktop"})
            with urllib.request.urlopen(request, timeout=8) as response:
                session.set_status("已连接，等待新画面…", "Connected, waiting for frames...")
                read_chunk = getattr(response, "read1", response.read)
                while not stop_event.is_set():
                    # read1 收到任意字节即刻返回，避免阻塞凑满缓冲区引入整帧额外延迟。
                    chunk = read_chunk(8192)
                    if not chunk:
                        break
                    frames, buffer = extract(buffer + chunk)
                    if not frames:
                        continue
                    for jpeg in reversed(frames):
                        frame = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
                        if frame is not None:
                            session.set_frame(frame)
                            break
        except (urllib.error.URLError, TimeoutError, OSError):
            pass
        session.lose_frame()
        buffer = b""
        if stop_event.wait(1.0):
            break


def load_font(pygame, size):
    paths = [
        "/usr/share/fonts/fandol/FandolHei-Regular.otf",
        "/usr/share/fonts/google-droid-sans-fonts/DroidSansFallbackFull.ttf",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "/usr/share/fonts/wqy-microhei/wqy-microhei.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/google-noto-sans-cjk-vf-fonts/NotoSansCJK-VF.ttc",
        "C:/Windows/Fonts/msyh.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Light.ttc",
    ]
    for path in paths:
        if not os.path.isfile(path):
            continue
        try:
            return pygame.font.Font(path, size), True
        except (OSError, pygame.error):
            continue
    for name in ("noto sans cjk sc", "source han sans cn", "wqy-microhei", "microsoft yahei", "pingfang sc"):
        matched = pygame.font.match_font(name)
        if not matched:
            continue
        try:
            return pygame.font.Font(matched, size), True
        except (OSError, pygame.error):
            continue
    return pygame.font.SysFont("sans", size), False


def install_signal(stop_event, session):
    import signal

    def handle(_signum, _frame):
        session.set_drive(0.0, 0.0, False)
        session.quit = True
        stop_event.set()

    signal.signal(signal.SIGINT, handle)
    signal.signal(signal.SIGTERM, handle)


def run_window(session, sender, sender_thread, stop_event, view_only):
    try:
        import cv2
        import numpy as np
        import pygame
    except ImportError:
        raise SystemExit(
            "电脑端桌面窗口需要 OpenCV、NumPy 和 pygame。\n"
            "可运行：python3 -m pip install -r extensions/manual/requirements.txt\n"
            "或直接在浏览器打开 http://小车IP:8090/ 使用美化网页座舱（无需安装 pygame）。"
        )

    pygame.display.init()
    pygame.font.init()
    screen = pygame.display.set_mode((WINDOW_WIDTH, WINDOW_HEIGHT))
    pygame.display.set_caption("PI-ROVER FPV 远程驾驶舱")
    font, chinese = load_font(pygame, 18)
    small_font, _ = load_font(pygame, 15)
    clock = pygame.time.Clock()

    key_map = {
        pygame.K_w: "forward",
        pygame.K_s: "backward",
        pygame.K_a: "left",
        pygame.K_d: "right",
    }
    gear_map = {pygame.K_1: GEARS[0], pygame.K_2: GEARS[1], pygame.K_3: GEARS[2]}
    shift_keys = {pygame.K_LSHIFT, pygame.K_RSHIFT}
    arrow_keys = {pygame.K_UP, pygame.K_DOWN, pygame.K_LEFT, pygame.K_RIGHT}

    drive_keys = DriveKeys()
    held_shifts = set()
    held_arrows = set()
    mouse_locked = False
    dragging = False
    cached_seq = -1
    cached_surface = None
    cached_pos = (0, 0)
    last_reset_counter = 0
    notice_text = ""
    notice_until = 0.0
    focus_lost = getattr(pygame, "WINDOWFOCUSLOST", None)
    minimized = getattr(pygame, "WINDOWMINIMIZED", None)

    def set_mouse_lock(locked):
        nonlocal mouse_locked
        mouse_locked = bool(locked)
        pygame.event.set_grab(mouse_locked)
        pygame.mouse.set_visible(not mouse_locked)
        if mouse_locked:
            pygame.mouse.get_rel()

    def clear_inputs():
        nonlocal dragging
        drive_keys.clear()
        held_shifts.clear()
        held_arrows.clear()
        dragging = False
        if mouse_locked:
            set_mouse_lock(False)
        session.set_drive(0.0, 0.0, False)

    def sync_drive():
        throttle, steer = drive_keys.vector(key_map)
        session.set_drive(throttle, steer, bool(held_shifts))

    try:
        while not session.quit and not stop_event.is_set():
            dt = clock.tick(30) / 1000.0

            if not pygame.key.get_focused() and (drive_keys.action(key_map) != "stop" or mouse_locked):
                clear_inputs()

            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    session.quit = True
                elif (focus_lost is not None and event.type == focus_lost) or (
                    minimized is not None and event.type == minimized
                ):
                    clear_inputs()
                elif event.type == pygame.KEYDOWN and not getattr(event, "repeat", False):
                    if event.key == pygame.K_ESCAPE:
                        if mouse_locked:
                            set_mouse_lock(False)
                        else:
                            session.quit = True
                    elif event.key == pygame.K_q:
                        session.quit = True
                    elif event.key == pygame.K_p:
                        snap = session.snapshot()["frame"]
                        if snap is not None:
                            out = Path(f"pi-rover-{time.strftime('%Y%m%d-%H%M%S')}.jpg")
                            cv2.imwrite(str(out), snap)
                            notice_text = f"截图已保存：{out.name}" if chinese else f"Saved {out.name}"
                            notice_until = time.monotonic() + 2.5
                    elif view_only:
                        continue
                    elif event.key == pygame.K_SPACE:
                        clear_inputs()
                    elif event.key in (pygame.K_f, pygame.K_TAB):
                        set_mouse_lock(not mouse_locked)
                    elif event.key == pygame.K_r:
                        session.request_center()
                    elif event.key in gear_map:
                        spd = session.set_base_speed(gear_map[event.key])
                        notice_text = f"速度切换至 {spd}%" if chinese else f"Speed {spd}%"
                        notice_until = time.monotonic() + 1.8
                    elif event.key in (pygame.K_EQUALS, pygame.K_PLUS, pygame.K_KP_PLUS):
                        session.set_base_speed(session.base_speed + 2)
                    elif event.key in (pygame.K_MINUS, pygame.K_KP_MINUS):
                        session.set_base_speed(session.base_speed - 2)
                    elif event.key in key_map:
                        drive_keys.press(event.key)
                        sync_drive()
                    elif event.key in shift_keys:
                        held_shifts.add(event.key)
                        sync_drive()
                    elif event.key in arrow_keys:
                        held_arrows.add(event.key)
                elif event.type == pygame.KEYUP and not view_only:
                    if event.key in key_map:
                        drive_keys.release(event.key)
                        sync_drive()
                    elif event.key in shift_keys:
                        held_shifts.discard(event.key)
                        sync_drive()
                    elif event.key in arrow_keys:
                        held_arrows.discard(event.key)
                elif not view_only and event.type == pygame.MOUSEBUTTONDOWN:
                    if event.button == 1 and not mouse_locked:
                        dragging = True
                    elif event.button == 2:
                        session.request_center()
                elif not view_only and event.type == pygame.MOUSEBUTTONUP:
                    if event.button == 1:
                        dragging = False
                elif not view_only and event.type == pygame.MOUSEMOTION:
                    if mouse_locked or dragging:
                        dx, dy = event.rel
                        if dx or dy:
                            session.add_gimbal_delta(dx * MOUSE_SENSITIVITY, dy * MOUSE_SENSITIVITY)

            if not view_only and held_arrows:
                step = 80.0 * dt
                dp = (step if pygame.K_RIGHT in held_arrows else 0.0) - (step if pygame.K_LEFT in held_arrows else 0.0)
                dtilt = (step if pygame.K_DOWN in held_arrows else 0.0) - (step if pygame.K_UP in held_arrows else 0.0)
                if dp or dtilt:
                    session.add_gimbal_delta(dp, dtilt)

            snap = session.snapshot()
            if snap["reset_counter"] != last_reset_counter:
                last_reset_counter = snap["reset_counter"]
                drive_keys.clear()
                held_shifts.clear()

            # 画面缓存缩放：仅当收到新帧时重新转换，大幅节省电脑 CPU
            frame = snap["frame"]
            if frame is None:
                cached_surface = None
                cached_seq = -1
            elif snap["frame_seq"] != cached_seq:
                rgb = np.ascontiguousarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                fh, fw = rgb.shape[:2]
                raw_surface = pygame.image.frombuffer(rgb.tobytes(), (fw, fh), "RGB")
                scale = min(WINDOW_WIDTH / fw, PICTURE_HEIGHT / fh)
                size = (max(1, int(fw * scale)), max(1, int(fh * scale)))
                cached_surface = pygame.transform.smoothscale(raw_surface, size)
                cached_pos = ((WINDOW_WIDTH - size[0]) // 2, (PICTURE_HEIGHT - size[1]) // 2)
                cached_seq = snap["frame_seq"]

            screen.fill((15, 19, 23))
            if cached_surface is not None:
                screen.blit(cached_surface, cached_pos)

            # 轻量化中心光学准星
            cx, cy = WINDOW_WIDTH // 2, PICTURE_HEIGHT // 2
            reticle_color = (44, 200, 184) if (mouse_locked or dragging) else (237, 242, 246)
            pygame.draw.line(screen, reticle_color, (cx - 12, cy), (cx - 5, cy), 1)
            pygame.draw.line(screen, reticle_color, (cx + 5, cy), (cx + 12, cy), 1)
            pygame.draw.line(screen, reticle_color, (cx, cy - 12), (cx, cy - 5), 1)
            pygame.draw.line(screen, reticle_color, (cx, cy + 5), (cx, cy + 12), 1)

            # 底部仪表栏
            pygame.draw.rect(screen, (23, 29, 35), (0, PICTURE_HEIGHT, WINDOW_WIDTH, WINDOW_HEIGHT - PICTURE_HEIGHT))
            pygame.draw.line(screen, (48, 58, 68), (0, PICTURE_HEIGHT), (WINDOW_WIDTH, PICTURE_HEIGHT), 1)

            status_txt = snap["status_zh"] if chinese else snap["status_en"]
            link_txt = snap["link_zh"] if chinese else snap["link_en"]
            rtt_txt = f"{snap['rtt_ms']}ms" if snap["rtt_ms"] is not None else "--ms"
            g = snap["gimbal"]
            g_txt = (
                f"云台 {g.get('pan', 80):.0f}°/{g.get('tilt', 10):.0f}°"
                if chinese
                else f"GIMBAL {g.get('pan', 80):.0f}/{g.get('tilt', 10):.0f}"
            ) if g.get("available") else ""
            lock_txt = (" [鼠标视角已锁定]" if chinese else " [MOUSE LOCKED]") if mouse_locked else ""
            l_pwm, r_pwm = snap["wheel_cmd"]
            top_line = (
                f"{status_txt}  |  {snap['fps']:.0f} FPS  |  {rtt_txt}  |  "
                f"L:{l_pwm} R:{r_pwm} ({snap['base_speed']}%)  {g_txt}  {link_txt}{lock_txt}"
            )
            if time.monotonic() < notice_until and notice_text:
                top_line = notice_text + "   |   " + top_line

            help_text = (
                "只看画面  |  P 截图  |  Q 退出"
                if view_only and chinese
                else "View only | P snapshot | Q quit"
                if view_only
                else "WASD 连续行驶(支持组合弧线) | Shift 加速 | 拖拽或按 F 锁鼠标转云台 | R 回中 | 1/2/3 换档 | P 截图 | 空格急停 | Q 退出"
                if chinese
                else "WASD drive | Shift boost | Drag or F lock mouse look | R center | 1/2/3 gear | P snap | Space stop | Q quit"
            )
            screen.blit(font.render(top_line, True, (237, 242, 246)), (14, PICTURE_HEIGHT + 12))
            screen.blit(small_font.render(help_text, True, (138, 153, 168)), (14, PICTURE_HEIGHT + 42))
            pygame.display.flip()
    finally:
        clear_inputs()
        stop_event.set()
        if sender_thread is not None:
            sender_thread.join(timeout=0.5)
        sender.send_stop_now()
        pygame.display.quit()


def self_test():
    session = Session()
    session.set_frame(object())
    session.set_drive(1.0, 1.0, boost=True)
    t, s, eff, dp, dt, center = session.pop_control_work()
    assert (t, s, eff) == (1.0, 1.0, 35)
    assert (dp, dt, center) == (0.0, 0.0, False)
    session.add_gimbal_delta(12.5, -6.0)
    _, _, _, dp, dt, center = session.pop_control_work()
    assert abs(dp - 12.5) < 1e-6 and abs(dt + 6.0) < 1e-6 and center is False
    session.request_center()
    _, _, _, dp, dt, center = session.pop_control_work()
    assert center is True and dp == 0.0 and dt == 0.0
    session.lose_frame()
    t, s, _, _, _, _ = session.pop_control_work()
    assert (t, s) == (0.0, 0.0)
    print("桌面客户端状态自测通过")


def main(argv):
    if argv == ["--self-test"]:
        self_test()
        return 0
    view_only = "--view" in argv
    arguments = [item for item in argv if item != "--view"]
    if len(arguments) != 1:
        raise SystemExit(
            "用法：python3 extensions/manual/desktop.py 小车IP [--view]\n"
            "例如：python3 extensions/manual/desktop.py 192.168.1.20\n"
            "提示：也可以直接用浏览器访问 http://小车IP:8090/ 使用美化网页座舱。"
        )
    host, port = parse_target(arguments[0], PORT)
    stream = f"http://{host}:{port}/stream"
    session = Session()
    stop_event = threading.Event()
    install_signal(stop_event, session)
    threading.Thread(
        target=read_frames, args=(stream, session, stop_event), daemon=True
    ).start()
    client = KeepAliveClient(host, port, timeout=1.0)
    sender = Sender(client, session, stop_event, view_only)
    sender_thread = None
    if not view_only:
        sender_thread = threading.Thread(target=sender.loop, daemon=True)
        sender_thread.start()
    print(f"正在连接 {host}:{port}。也可用浏览器打开 http://{host}:{port}/ 使用网页驾驶舱。", flush=True)
    try:
        run_window(session, sender, sender_thread, stop_event, view_only)
    except Exception as error:
        stop_event.set()
        if error.__class__.__name__ == "error":
            raise SystemExit(f"无法打开桌面窗口：{error}") from error
        raise
    finally:
        client.close()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        raise SystemExit(130)
