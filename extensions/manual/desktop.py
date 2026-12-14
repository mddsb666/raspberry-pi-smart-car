#!/usr/bin/env python3
"""电脑端：窗口显示小车摄像头，按住 WASD 行驶，方向键上/下调节云台俯仰。"""

import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from drive_state import LABELS, TILT_LABELS, HeldKeys
from jpeg_stream import extract, parse_target

PORT = 8090
WINDOW_WIDTH = 960
WINDOW_HEIGHT = 600
PICTURE_HEIGHT = 540

os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

try:
    import cv2
    import numpy as np
    import pygame
except ImportError:
    raise SystemExit(
        "电脑端需要 OpenCV、NumPy 和 pygame。\n"
        "可以运行：python3 -m pip install -r extensions/manual/requirements.txt\n"
        "如果系统不允许直接 pip，请改用发行版软件包，例如 Fedora："
        "sudo dnf install python3-opencv python3-pygame python3-numpy"
    )


KEYS = {
    pygame.K_w: "forward",
    pygame.K_a: "left",
    pygame.K_s: "backward",
    pygame.K_d: "right",
}

TILT_HOLD_KEYS = {
    pygame.K_UP: "up",
    pygame.K_DOWN: "down",
}
TILT_REPEAT_SECONDS = 0.45


class Session:
    def __init__(self):
        self.lock = threading.Lock()
        self.frame = None
        self.frame_at = None
        self.action = "stop"
        self.status = "正在连接小车摄像头…"
        self.link = ""
        self.tilt_info = ""
        self.quit = False

    def set_frame(self, frame):
        with self.lock:
            self.frame = frame
            self.frame_at = time.monotonic()
            self.status = "画面已连接"

    def set_status(self, status):
        with self.lock:
            self.status = status

    def lose_frame(self):
        with self.lock:
            self.frame = None
            self.frame_at = None
            self.action = "stop"
            self.status = "画面已断开，正在重新连接…"

    def set_link(self, link):
        with self.lock:
            self.link = link

    def set_tilt_info(self, tilt_info):
        with self.lock:
            self.tilt_info = tilt_info

    def set_action(self, action):
        with self.lock:
            self.action = action

    def snapshot(self):
        with self.lock:
            self._expire_frame_locked()
            return self.frame, self.action, self.status, self.link, self.tilt_info

    def drive_action(self):
        with self.lock:
            self._expire_frame_locked()
            return self.action if self.frame is not None else "stop"

    def _expire_frame_locked(self):
        if self.frame_at is not None and time.monotonic() - self.frame_at >= 0.8:
            self.frame = None
            self.frame_at = None
            self.action = "stop"
            self.status = "没有新画面，已暂停行驶"


def post_action(url, action):
    request = urllib.request.Request(url, data=action.encode(), method="POST")
    with urllib.request.urlopen(request, timeout=1.0) as response:
        response.read()


def request_tilt(url, action=None):
    method = "GET" if action is None else "POST"
    data = None if action is None else action.encode()
    request = urllib.request.Request(url, data=data, method=method)
    with urllib.request.urlopen(request, timeout=1.5) as response:
        raw = response.read().decode("utf-8", "replace")
        return response.status, json.loads(raw) if raw.strip() else None


def format_tilt_status(payload):
    if not payload.get("enabled", True):
        return "云台未启用"
    if payload.get("error"):
        return "云台错误"
    target = payload.get("target")
    if target is None:
        return ""
    min_angle = payload.get("min")
    max_angle = payload.get("max")
    if target in (min_angle, max_angle):
        return f"云台 {target}°(极限)"
    return f"云台 {target}°"


class TiltSender:
    def __init__(self, url, session, stop_event, view_only):
        self.url = url
        self.session = session
        self.stop_event = stop_event
        self.view_only = view_only
        self.condition = threading.Condition()
        self.pending = deque()
        self.held = None
        self.known = False
        self.last_sent = 0.0

    def trigger(self, action):
        if self.view_only:
            return
        with self.condition:
            if len(self.pending) < 4:
                self.pending.append(action)
            self.condition.notify_all()

    def set_held(self, action):
        if self.view_only:
            return
        with self.condition:
            self.held = action
            self.condition.notify_all()

    def wake(self):
        with self.condition:
            self.condition.notify_all()

    def _query_initial(self):
        try:
            _status, payload = request_tilt(self.url)
        except urllib.error.HTTPError as error:
            if error.code == 404:
                self.known = True
            return
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
            return
        self.known = True
        if isinstance(payload, dict):
            self.session.set_tilt_info(format_tilt_status(payload))

    def _send(self, action):
        try:
            _status, payload = request_tilt(self.url, action)
        except urllib.error.HTTPError as error:
            text = "云台请求失败"
            try:
                payload = json.loads(error.read().decode("utf-8", "replace"))
                if isinstance(payload, dict) and payload.get("error"):
                    text = payload["error"]
            except (ValueError, OSError):
                if error.code == 404:
                    text = "车端不支持云台"
            self.session.set_tilt_info(text)
            return
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
            self.session.set_tilt_info("云台指令发送失败")
            return
        self.known = True
        if isinstance(payload, dict):
            self.session.set_tilt_info(format_tilt_status(payload))
        else:
            self.session.set_tilt_info(f"云台：{TILT_LABELS.get(action, action)}")

    def loop(self):
        if self.view_only:
            return
        last_probe = 0.0
        while not self.stop_event.is_set():
            action = None
            should_probe = False
            with self.condition:
                now = time.monotonic()
                if self.pending:
                    action = self.pending.popleft()
                elif self.held is not None and now - self.last_sent >= TILT_REPEAT_SECONDS:
                    action = self.held
                elif not self.known and now - last_probe >= 1.5:
                    should_probe = True
                else:
                    timeout = 0.5
                    if self.held is not None:
                        timeout = max(0.02, TILT_REPEAT_SECONDS - (now - self.last_sent))
                    self.condition.wait(timeout=timeout)
                    continue
            if should_probe:
                last_probe = time.monotonic()
                self._query_initial()
                continue
            self._send(action)
            with self.condition:
                self.last_sent = time.monotonic()


class Sender:
    def __init__(self, url, session, stop_event, view_only):
        self.url = url
        self.session = session
        self.stop_event = stop_event
        self.view_only = view_only
        self.last_sent = None

    def send(self, action):
        post_action(self.url, action)
        self.last_sent = action
        self.session.set_link(f"指令：{LABELS[action]}")

    def loop(self):
        if self.view_only:
            return
        last_time = 0.0
        while not self.stop_event.is_set():
            action = self.session.drive_action()
            now = time.monotonic()
            due = action != self.last_sent or (action != "stop" and now - last_time >= 0.2)
            if due:
                try:
                    self.send(action)
                    last_time = time.monotonic()
                except (urllib.error.URLError, TimeoutError, OSError):
                    self.session.set_action("stop")
                    self.session.set_link("指令发送失败，小车会在失联后停车")
            self.stop_event.wait(0.05)


def read_frames(stream_url, session, stop_event):
    buffer = b""
    while not stop_event.is_set():
        try:
            request = urllib.request.Request(stream_url, headers={"User-Agent": "car-desktop"})
            with urllib.request.urlopen(request, timeout=8) as response:
                session.set_status("已连接，等待新画面…")
                while not stop_event.is_set():
                    chunk = response.read(4096)
                    if not chunk:
                        break
                    frames, buffer = extract(buffer + chunk)
                    for jpeg in frames:
                        frame = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
                        if frame is not None:
                            session.set_frame(frame)
        except (urllib.error.URLError, TimeoutError, OSError):
            pass
        session.lose_frame()
        buffer = b""
        if stop_event.wait(1):
            break


def load_font(size):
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


def frame_surface(frame):
    rgb = np.ascontiguousarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
    height, width = rgb.shape[:2]
    surface = pygame.image.frombuffer(rgb.tobytes(), (width, height), "RGB")
    return surface.copy()


def draw(screen, font, chinese, session, view_only):
    frame, action, status, link, tilt_info = session.snapshot()
    screen.fill((20, 20, 20))
    if frame is not None:
        surface = frame_surface(frame)
        width, height = surface.get_size()
        scale = min(WINDOW_WIDTH / width, PICTURE_HEIGHT / height)
        size = (max(1, int(width * scale)), max(1, int(height * scale)))
        scaled = pygame.transform.smoothscale(surface, size)
        screen.blit(scaled, ((WINDOW_WIDTH - size[0]) // 2, (PICTURE_HEIGHT - size[1]) // 2))
    help_text = (
        "WASD 行驶  空格/松开停车  ↑/↓ 云台俯仰  C 云台回中  Q 退出"
        if chinese else
        "WASD drive  Space/release stop  Up/Down tilt  C center  Q quit"
    )
    if view_only:
        help_text = "只看画面   Q 退出" if chinese else "view only   Q quit"
    parts = [status, link, LABELS.get(action, action)]
    if tilt_info and not view_only:
        parts.append(tilt_info)
    line = "  ".join(part for part in parts if part)
    screen.blit(font.render(line, True, (240, 240, 240)), (16, PICTURE_HEIGHT + 8))
    screen.blit(font.render(help_text, True, (180, 180, 180)), (16, PICTURE_HEIGHT + 32))
    pygame.display.flip()


def install_signal(stop_event, session):
    import signal

    def handle(_signum, _frame):
        session.set_action("stop")
        session.quit = True
        stop_event.set()

    signal.signal(signal.SIGINT, handle)
    signal.signal(signal.SIGTERM, handle)


def run_window(session, sender, tilt_sender, stop_event, view_only):
    pygame.display.init()
    pygame.font.init()
    screen = pygame.display.set_mode((WINDOW_WIDTH, WINDOW_HEIGHT))
    pygame.display.set_caption("小车摄像头")
    font, chinese = load_font(22)
    clock = pygame.time.Clock()
    held = HeldKeys()
    held_tilt = HeldKeys()
    focus_lost = getattr(pygame, "WINDOWFOCUSLOST", None)
    try:
        while not session.quit and not stop_event.is_set():
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    session.quit = True
                elif focus_lost is not None and event.type == focus_lost:
                    held.clear()
                    held_tilt.clear()
                    session.set_action("stop")
                    tilt_sender.set_held(None)
                elif event.type == pygame.KEYDOWN and not getattr(event, "repeat", False):
                    if event.key in (pygame.K_q, pygame.K_ESCAPE):
                        session.quit = True
                    elif view_only:
                        held.clear()
                        session.set_action("stop")
                    elif event.key == pygame.K_SPACE:
                        held.clear()
                        session.set_action("stop")
                    elif event.key in KEYS:
                        held.press(event.key)
                        session.set_action(held.action(KEYS))
                    elif event.key in TILT_HOLD_KEYS:
                        held_tilt.press(event.key)
                        tilt_sender.set_held(held_tilt.action(TILT_HOLD_KEYS, default=None))
                        tilt_sender.trigger(TILT_HOLD_KEYS[event.key])
                    elif event.key == pygame.K_c:
                        tilt_sender.trigger("center")
                elif event.type == pygame.KEYUP and not view_only:
                    if event.key in KEYS:
                        held.release(event.key)
                        session.set_action(held.action(KEYS))
                    elif event.key in TILT_HOLD_KEYS:
                        held_tilt.release(event.key)
                        tilt_sender.set_held(held_tilt.action(TILT_HOLD_KEYS, default=None))
            draw(screen, font, chinese, session, view_only)
            clock.tick(30)
    finally:
        session.set_action("stop")
        tilt_sender.set_held(None)
        if not view_only:
            try:
                sender.send("stop")
            except (urllib.error.URLError, TimeoutError, OSError):
                pass
        stop_event.set()
        tilt_sender.wake()
        pygame.display.quit()


def main(argv):
    view_only = "--view" in argv
    arguments = [item for item in argv if item != "--view"]
    if len(arguments) != 1:
        raise SystemExit(
            "用法：python3 extensions/manual/desktop.py 小车IP [--view]\n"
            "例如：python3 extensions/manual/desktop.py 192.168.1.20\n"
            "--view 只显示画面，不发送行驶与云台指令。窗口需要处于焦点才能接收按键。"
        )
    host, port = parse_target(arguments[0], PORT)
    stream = f"http://{host}:{port}/stream"
    drive = f"http://{host}:{port}/drive"
    tilt = f"http://{host}:{port}/tilt"
    session = Session()
    stop_event = threading.Event()
    install_signal(stop_event, session)
    threading.Thread(
        target=read_frames, args=(stream, session, stop_event), daemon=True
    ).start()
    sender = Sender(drive, session, stop_event, view_only)
    tilt_sender = TiltSender(tilt, session, stop_event, view_only)
    if not view_only:
        threading.Thread(target=sender.loop, daemon=True).start()
        threading.Thread(target=tilt_sender.loop, daemon=True).start()
    print(f"正在连接 {host}:{port}。请点击画面窗口后使用 WASD 行驶，↑/↓ 和 C 控制云台俯仰。", flush=True)
    try:
        run_window(session, sender, tilt_sender, stop_event, view_only)
    except pygame.error as error:
        stop_event.set()
        tilt_sender.wake()
        raise SystemExit(f"无法打开桌面窗口：{error}") from error
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        raise SystemExit(130)
