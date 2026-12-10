#!/usr/bin/env python3
"""电脑端：窗口显示小车摄像头，按住 WASD 行驶，松开停车。"""

import os
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from drive_state import LABELS, HeldKeys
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


class Session:
    def __init__(self):
        self.lock = threading.Lock()
        self.frame = None
        self.frame_at = None
        self.action = "stop"
        self.status = "正在连接小车摄像头…"
        self.link = ""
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

    def set_action(self, action):
        with self.lock:
            self.action = action

    def snapshot(self):
        with self.lock:
            self._expire_frame_locked()
            return self.frame, self.action, self.status, self.link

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
    frame, action, status, link = session.snapshot()
    screen.fill((20, 20, 20))
    if frame is not None:
        surface = frame_surface(frame)
        width, height = surface.get_size()
        scale = min(WINDOW_WIDTH / width, PICTURE_HEIGHT / height)
        size = (max(1, int(width * scale)), max(1, int(height * scale)))
        scaled = pygame.transform.smoothscale(surface, size)
        screen.blit(scaled, ((WINDOW_WIDTH - size[0]) // 2, (PICTURE_HEIGHT - size[1]) // 2))
    help_text = (
        "W 前进   A 左转   S 后退   D 右转   空格或松开停车   Q 退出"
        if chinese else
        "W forward  A left  S back  D right  release or space stops  Q quit"
    )
    if view_only:
        help_text = "只看画面   Q 退出" if chinese else "view only   Q quit"
    line = f"{status}  {link}  {LABELS.get(action, action)}"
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


def run_window(session, sender, stop_event, view_only):
    pygame.display.init()
    pygame.font.init()
    screen = pygame.display.set_mode((WINDOW_WIDTH, WINDOW_HEIGHT))
    pygame.display.set_caption("小车摄像头")
    font, chinese = load_font(22)
    clock = pygame.time.Clock()
    held = HeldKeys()
    focus_lost = getattr(pygame, "WINDOWFOCUSLOST", None)
    try:
        while not session.quit and not stop_event.is_set():
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    session.quit = True
                elif focus_lost is not None and event.type == focus_lost:
                    held.clear()
                    session.set_action("stop")
                elif event.type == pygame.KEYDOWN and not getattr(event, "repeat", False):
                    if event.key in (pygame.K_q, pygame.K_ESCAPE):
                        session.quit = True
                    elif event.key == pygame.K_SPACE or view_only:
                        held.clear()
                        session.set_action("stop")
                    elif event.key in KEYS:
                        held.press(event.key)
                        session.set_action(held.action(KEYS))
                elif event.type == pygame.KEYUP and not view_only:
                    held.release(event.key)
                    session.set_action(held.action(KEYS))
            draw(screen, font, chinese, session, view_only)
            clock.tick(30)
    finally:
        session.set_action("stop")
        if not view_only:
            try:
                sender.send("stop")
            except (urllib.error.URLError, TimeoutError, OSError):
                pass
        stop_event.set()
        pygame.display.quit()


def main(argv):
    view_only = "--view" in argv
    arguments = [item for item in argv if item != "--view"]
    if len(arguments) != 1:
        raise SystemExit(
            "用法：python3 extensions/manual/desktop.py 小车IP [--view]\n"
            "例如：python3 extensions/manual/desktop.py 192.168.1.20\n"
            "--view 只显示画面，不发送行驶指令。窗口需要处于焦点才能接收按键。"
        )
    host, port = parse_target(arguments[0], PORT)
    stream = f"http://{host}:{port}/stream"
    drive = f"http://{host}:{port}/drive"
    session = Session()
    stop_event = threading.Event()
    install_signal(stop_event, session)
    threading.Thread(
        target=read_frames, args=(stream, session, stop_event), daemon=True
    ).start()
    sender = Sender(drive, session, stop_event, view_only)
    if not view_only:
        threading.Thread(target=sender.loop, daemon=True).start()
    print(f"正在连接 {host}:{port}。请点击画面窗口后使用 WASD。", flush=True)
    try:
        run_window(session, sender, stop_event, view_only)
    except pygame.error as error:
        stop_event.set()
        raise SystemExit(f"无法打开桌面窗口：{error}") from error
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        raise SystemExit(130)
