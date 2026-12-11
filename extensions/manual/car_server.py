#!/usr/bin/env python3
"""树莓派端：低延迟摄像头推流、游戏式连续行驶控制、鼠标云台控制与网页座舱服务。"""

import argparse
import http.client
import json
import math
import signal
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from common.gimbal import (
    DEFAULT_PAN_CENTER,
    DEFAULT_PAN_CHANNEL,
    DEFAULT_PAN_RANGE,
    DEFAULT_TILT_CENTER,
    DEFAULT_TILT_CHANNEL,
    DEFAULT_TILT_RANGE,
    GimbalController,
    PCA9685Driver,
    VirtualGimbalDriver,
)
from common.http_stream import FrameBroker, ReuseServer, encode_jpeg, local_ip, respond_stream
from common.motors import FRAME_TIMEOUT
from drive_state import ACTIONS, LABELS, DriveState, validate_speed
from jpeg_stream import extract

PORT = 8090
WEB_DIR = Path(__file__).resolve().with_name("web")
ASSET_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
}
MAX_POST_BYTES = 1024


class App:
    service = None


class CameraUnavailable(Exception):
    pass


def read_cpu_temp():
    try:
        raw = Path("/sys/class/thermal/thermal_zone0/temp").read_text(encoding="ascii").strip()
        return round(int(raw) / 1000.0, 1)
    except (OSError, ValueError):
        return None


class VirtualMotors:
    """演示或无硬件模式下的虚拟差速电机。"""

    def __init__(self):
        self.lock = threading.Lock()
        self.command = (0, 0)

    def set_signed(self, left, right):
        with self.lock:
            self.command = (int(round(left)), int(round(right)))

    def stop(self):
        self.set_signed(0, 0)

    def close(self):
        self.stop()


class DemoCamera:
    """用于无树莓派硬件时本地联调与体验的实时 3D 透视模拟摄像头。"""

    def __init__(self, width, height, motors, gimbal, fps=24):
        import cv2
        import numpy as np

        self.cv2 = cv2
        self.np = np
        self.width = width
        self.height = height
        self.motors = motors
        self.gimbal = gimbal
        self.interval = 1.0 / max(1, int(fps))
        self._last = time.monotonic()
        self._x = 0.0
        self._z = 0.0
        self._heading = 0.0
        self._pillars = [
            (-1.8, 3.5, (52, 168, 224)),
            (2.2, 4.8, (186, 178, 52)),
            (-2.8, 7.5, (72, 196, 172)),
            (1.6, 8.2, (82, 128, 232)),
            (0.0, 11.5, (72, 174, 245)),
            (-3.4, 12.2, (165, 165, 175)),
            (3.4, 13.5, (140, 180, 150)),
        ]

    def read(self):
        now = time.monotonic()
        wait = self.interval - (now - self._last)
        if wait > 0:
            time.sleep(wait)
            now = time.monotonic()
        dt = min(0.1, max(0.005, now - self._last))
        self._last = now

        with self.motors.lock:
            left, right = self.motors.command
        linear = ((left + right) / 2.0) / 25.0 * 1.85
        angular = ((left - right) / 25.0) * 1.15
        self._heading += angular * dt
        self._x += math.sin(self._heading) * linear * dt
        self._z += math.cos(self._heading) * linear * dt

        gstate = self.gimbal.state() if self.gimbal is not None else {}
        pan_rel = math.radians((gstate.get("pan", DEFAULT_PAN_CENTER) - DEFAULT_PAN_CENTER) * 1.1)
        tilt_rel = (gstate.get("tilt", DEFAULT_TILT_CENTER) - DEFAULT_TILT_CENTER)
        yaw = self._heading + pan_rel

        cv2 = self.cv2
        np = self.np
        w, h = self.width, self.height
        horizon = int(h * 0.44 - tilt_rel * (h / 52.0))
        horizon = max(int(h * 0.12), min(int(h * 0.85), horizon))

        # 背景渐变：上方模拟冷调实验室墙面，下方模拟深灰测试场地
        y_coords = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
        frame = np.empty((h, w, 3), dtype=np.uint8)
        sky_mask = np.arange(h) < horizon
        sky_t = np.clip(y_coords / max(0.05, horizon / h), 0.0, 1.0)
        floor_t = np.clip((y_coords - horizon / h) / max(0.05, 1.0 - horizon / h), 0.0, 1.0)

        # BGR 颜色
        sky_b = (36 + 24 * sky_t).astype(np.uint8)
        sky_g = (31 + 20 * sky_t).astype(np.uint8)
        sky_r = (26 + 18 * sky_t).astype(np.uint8)
        flr_b = (28 + 20 * floor_t).astype(np.uint8)
        flr_g = (26 + 18 * floor_t).astype(np.uint8)
        flr_r = (24 + 16 * floor_t).astype(np.uint8)

        frame[sky_mask, :, 0] = sky_b[sky_mask]
        frame[sky_mask, :, 1] = sky_g[sky_mask]
        frame[sky_mask, :, 2] = sky_r[sky_mask]
        frame[~sky_mask, :, 0] = flr_b[~sky_mask]
        frame[~sky_mask, :, 1] = flr_g[~sky_mask]
        frame[~sky_mask, :, 2] = flr_r[~sky_mask]

        # 透视地格（随小车位移和云台转动真实移动）
        focal = w * 0.72
        cam_h = 0.42
        cos_y = math.cos(yaw)
        sin_y = math.sin(yaw)

        def project(wx, wy, wz):
            dx = wx - self._x
            dz = wz - self._z
            cx = dx * cos_y - dz * sin_y
            cz = dx * sin_y + dz * cos_y
            if cz <= 0.25:
                return None
            sx = int(w * 0.5 + (cx / cz) * focal)
            sy = int(horizon - ((wy - cam_h) / cz) * focal)
            return sx, sy, cz

        grid_min_x = int(math.floor(self._x)) - 9
        grid_max_x = grid_min_x + 19
        grid_min_z = int(math.floor(self._z)) - 9
        grid_max_z = grid_min_z + 19

        for gx in range(grid_min_x, grid_max_x + 1):
            pts = []
            for gz in range(grid_min_z, grid_max_z + 1):
                p = project(float(gx), 0.0, float(gz))
                if p is not None and -w <= p[0] <= 2 * w and -h <= p[1] <= 2 * h:
                    pts.append((p[0], p[1]))
                else:
                    if len(pts) >= 2:
                        color = (74, 88, 96) if gx % 3 == 0 else (46, 52, 58)
                        cv2.polylines(frame, [np.array(pts, dtype=np.int32)], False, color, 1, cv2.LINE_AA)
                    pts = []
            if len(pts) >= 2:
                color = (74, 88, 96) if gx % 3 == 0 else (46, 52, 58)
                cv2.polylines(frame, [np.array(pts, dtype=np.int32)], False, color, 1, cv2.LINE_AA)

        for gz in range(grid_min_z, grid_max_z + 1):
            pts = []
            for gx in range(grid_min_x, grid_max_x + 1):
                p = project(float(gx), 0.0, float(gz))
                if p is not None and -w <= p[0] <= 2 * w and -h <= p[1] <= 2 * h:
                    pts.append((p[0], p[1]))
                else:
                    if len(pts) >= 2:
                        color = (74, 88, 96) if gz % 3 == 0 else (46, 52, 58)
                        cv2.polylines(frame, [np.array(pts, dtype=np.int32)], False, color, 1, cv2.LINE_AA)
                    pts = []
            if len(pts) >= 2:
                color = (74, 88, 96) if gz % 3 == 0 else (46, 52, 58)
                cv2.polylines(frame, [np.array(pts, dtype=np.int32)], False, color, 1, cv2.LINE_AA)

        # 地平线参考线与方位刻度
        cv2.line(frame, (0, horizon), (w, horizon), (82, 96, 108), 1)
        for deg in range(0, 360, 15):
            diff = (math.radians(deg) - yaw + math.pi) % (2 * math.pi) - math.pi
            if abs(diff) < 0.72:
                sx = int(w * 0.5 + math.tan(diff) * focal)
                if 8 < sx < w - 8:
                    tall = 10 if deg % 45 == 0 else 5
                    cv2.line(frame, (sx, horizon - tall), (sx, horizon), (120, 138, 152), 1)

        # 3D 场馆标靶柱（按距离远近排序绘制）
        drawables = []
        for px, pz, color in self._pillars:
            # 周期平铺让小车开多远都有参照物
            wx = px + round((self._x - px) / 14.0) * 14.0
            wz = pz + round((self._z - pz) / 14.0) * 14.0
            base = project(wx, 0.0, wz)
            top = project(wx, 0.95, wz)
            if base is not None and top is not None and 0.4 < base[2] < 18.0:
                drawables.append((base[2], base, top, color))
        drawables.sort(key=lambda item: item[0], reverse=True)
        for dist, base, top, color in drawables:
            half_w = max(4, int(0.16 / dist * focal))
            x0, x1 = base[0] - half_w, base[0] + half_w
            y0, y1 = top[1], base[1]
            fade = max(0.32, min(1.0, 1.0 - dist / 20.0))
            fill = tuple(int(c * fade * 0.55) for c in color)
            edge = tuple(int(c * fade) for c in color)
            cv2.rectangle(frame, (x0, y0), (x1, y1), fill, -1)
            cv2.rectangle(frame, (x0, y0), (x1, y1), edge, 1, cv2.LINE_AA)
            cv2.line(frame, (x0, y0 + max(4, (y1 - y0) // 4)), (x1, y0 + max(4, (y1 - y0) // 4)), edge, 1)

        cv2.putText(
            frame,
            f"DEMO  X:{self._x:+.1f} Z:{self._z:+.1f}  HDG {math.degrees(self._heading) % 360:03.0f}",
            (12, 20),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.36,
            (124, 142, 156),
            1,
            cv2.LINE_AA,
        )
        return frame

    def close(self):
        return


class CarService:
    def __init__(
        self,
        motors,
        drive,
        *,
        gimbal=None,
        quality=72,
        max_fps=24,
        demo=False,
        encoder=None,
    ):
        self.motors = motors
        self.drive = drive
        self.gimbal = gimbal
        self.max_fps = max(1, int(max_fps))
        self.demo = bool(demo)
        self.motor_lock = threading.Lock()
        self.broker = FrameBroker(
            timeout=FRAME_TIMEOUT,
            quality=quality,
            encoder=encoder,
            now=drive.now,
        )
        self.stop_event = threading.Event()
        self.shown = "stop"
        self.camera_failures = 0
        self.started_at = drive.now()
        self._temp_cache = (0.0, None)

    def stopped(self):
        return self.stop_event.is_set()

    def latest_jpeg(self):
        return self.broker.latest_jpeg()

    def _camera_ready(self):
        return self.broker.ready()

    def _apply_locked(self):
        self.motors.set_signed(*self.drive.command)
        if self.drive.action != self.shown:
            self.shown = self.drive.action
            label = LABELS.get(self.shown, self.shown)
            left, right = self.drive.command
            print(f"动作：{label} (L={left}, R={right})", flush=True)

    def on_drive(self, action, speed=None):
        with self.motor_lock:
            if action not in ACTIONS:
                raise ValueError(action)
            if action != "stop" and (self.stopped() or not self._camera_ready()):
                self._set_action_locked("stop")
                raise CameraUnavailable
            return self._set_action_locked(action, speed=speed)

    def on_vector(self, throttle, steer, speed=None):
        with self.motor_lock:
            is_stop = abs(float(throttle)) < 0.05 and abs(float(steer)) < 0.05
            if not is_stop and (self.stopped() or not self._camera_ready()):
                self._set_action_locked("stop")
                raise CameraUnavailable
            changed = self.drive.set_vector(throttle, steer, speed=speed)
            if changed:
                self._apply_locked()
            return changed

    def on_speed(self, speed):
        with self.motor_lock:
            changed = self.drive.set_speed(speed)
            if changed:
                self._apply_locked()
            return self.drive.snapshot()

    def on_gimbal(self, *, dpan=None, dtilt=None, pan=None, tilt=None, center=False,
                  reverse_pan=None, reverse_tilt=None):
        if self.gimbal is None:
            return {
                "available": False,
                "pan": DEFAULT_PAN_CENTER,
                "tilt": DEFAULT_TILT_CENTER,
                "target_pan": DEFAULT_PAN_CENTER,
                "target_tilt": DEFAULT_TILT_CENTER,
                "pan_min": DEFAULT_PAN_RANGE[0],
                "pan_max": DEFAULT_PAN_RANGE[1],
                "pan_center": DEFAULT_PAN_CENTER,
                "tilt_min": DEFAULT_TILT_RANGE[0],
                "tilt_max": DEFAULT_TILT_RANGE[1],
                "tilt_center": DEFAULT_TILT_CENTER,
                "reverse_pan": True,
                "reverse_tilt": True,
                "active": False,
                "error": None,
            }
        if reverse_pan is not None or reverse_tilt is not None:
            self.gimbal.set_invert(reverse_pan=reverse_pan, reverse_tilt=reverse_tilt)
        if center:
            return self.gimbal.center()
        if pan is not None or tilt is not None:
            return self.gimbal.set_angles(pan=pan, tilt=tilt)
        if dpan is not None or dtilt is not None:
            dp = max(-45.0, min(45.0, float(dpan or 0.0)))
            dt = max(-45.0, min(45.0, float(dtilt or 0.0)))
            return self.gimbal.nudge(dp, dt)
        return self.gimbal.state()

    def _set_action_locked(self, action, speed=None):
        changed = self.drive.set_action(action, speed=speed)
        if changed:
            self._apply_locked()
        return changed

    def note_camera_failure(self):
        self.broker.clear()
        with self.motor_lock:
            self.camera_failures += 1
            self._set_action_locked("stop")
            return self.camera_failures == 1

    def note_camera_frame(self, jpeg, observed=None, size=None):
        if self.stopped():
            return False
        recovered = self.broker.publish_jpeg(jpeg, observed=observed, size=size)
        with self.motor_lock:
            self.camera_failures = 0
        return recovered

    def note_raw_frame(self, frame, observed=None):
        if self.stopped():
            return False
        recovered = self.broker.publish_frame(frame, observed=observed)
        with self.motor_lock:
            self.camera_failures = 0
        return recovered

    def _cached_temp(self):
        now = time.monotonic()
        last_at, last_val = self._temp_cache
        if now - last_at >= 2.0:
            last_val = read_cpu_temp()
            self._temp_cache = (now, last_val)
        return last_val

    def status(self):
        with self.motor_lock:
            drive_info = self.drive.snapshot()
        gimbal_info = self.on_gimbal()
        return {
            "camera": self.broker.stats(),
            "drive": drive_info,
            "gimbal": gimbal_info,
            "system": {
                "demo": self.demo,
                "uptime_s": round(max(0.0, self.drive.now() - self.started_at), 1),
                "temp_c": self._cached_temp(),
            },
        }

    def shutdown(self):
        self.stop_event.set()
        self.broker.close()
        with self.motor_lock:
            self._set_action_locked("stop")

    def watchdog(self):
        while not self.stop_event.is_set():
            reason = None
            with self.motor_lock:
                if (self.drive.action != "stop" or self.drive.command != (0, 0)) and not self._camera_ready():
                    self._set_action_locked("stop")
                    reason = "摄像头没有新画面，已停车。"
                elif self.drive.poll():
                    self._apply_locked()
                    reason = f"超过 {self.drive.watchdog:.1f} 秒没有指令，已停车。"
            if reason:
                print(reason, flush=True)
            self.stop_event.wait(0.05)

    def capture_loop(self, camera, _encode_jpeg=None):
        has_frame = False
        min_interval = 1.0 / self.max_fps
        while not self.stop_event.is_set():
            began = self.drive.now()
            try:
                frame = camera.read()
                observed = self.drive.now()
            except Exception as error:
                if self.note_camera_failure():
                    print(f"无法获取摄像头画面，已停车：{error}", file=sys.stderr)
                self.stop_event.wait(0.1)
                continue
            now = self.drive.now()
            if (
                frame is None
                or now - observed >= FRAME_TIMEOUT
                or (has_frame and observed - began >= FRAME_TIMEOUT)
            ):
                if self.note_camera_failure():
                    print("摄像头未提供可用画面，已停车。", flush=True)
                self.stop_event.wait(0.05)
                continue
            has_frame = True
            if self.note_raw_frame(frame, observed):
                print("摄像头画面已就绪，可通过网页或桌面端连接。", flush=True)
            remain = min_interval - (self.drive.now() - began)
            if remain > 0.002:
                self.stop_event.wait(remain)


def _finite_opt(payload, key):
    if key not in payload or payload[key] is None:
        return None
    val = payload[key]
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
        raise ValueError(f"{key} 必须是有效数值")
    return float(val)


def _bool_opt(payload, key):
    if key not in payload or payload[key] is None:
        return None
    val = payload[key]
    if not isinstance(val, bool):
        raise ValueError(f"{key} 必须是布尔值")
    return val


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self):
        super().setup()
        self.request.settimeout(5.0)

    def do_GET(self):
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        service = App.service
        try:
            if path == "/stream":
                self.close_connection = True
                query = urllib.parse.parse_qs(parsed.query)
                fps = service.max_fps
                if "fps" in query:
                    try:
                        fps = max(1, min(service.max_fps, int(query["fps"][0])))
                    except ValueError:
                        pass
                respond_stream(self, should_stop=service.stopped, broker=service.broker, max_fps=fps)
                return

            if path == "/snapshot":
                jpeg = service.latest_jpeg()
                if not jpeg:
                    self._send_json(503, {"error": "摄像头暂无可用画面。"})
                    return
                self._send_bytes(
                    200,
                    jpeg,
                    "image/jpeg",
                    extra_headers={
                        "Cache-Control": "no-store",
                        "Content-Disposition": 'inline; filename="car-snapshot.jpg"',
                    },
                )
                return

            if path == "/api/status":
                self._send_json(200, service.status())
                return

            if path == "/" or path == "/index.html":
                index_file = WEB_DIR / "index.html"
                if index_file.is_file():
                    self._send_bytes(
                        200,
                        index_file.read_bytes(),
                        ASSET_TYPES[".html"],
                        extra_headers={"Cache-Control": "no-cache"},
                    )
                    return
                body = (
                    "手动控制已启动。\n"
                    "画面：/stream\n"
                    "指令：POST /drive 或 POST /api/control\n"
                ).encode("utf-8")
                self._send_bytes(200, body, "text/plain; charset=utf-8")
                return

            if path.startswith("/assets/"):
                name = path[len("/assets/"):]
                if not name or "/" in name or "\\" in name or ".." in name:
                    self._send_bytes(404, "没有这个资源。\n".encode("utf-8"), "text/plain; charset=utf-8")
                    return
                asset = WEB_DIR / name
                content_type = ASSET_TYPES.get(asset.suffix.lower())
                if not content_type or not asset.is_file():
                    self._send_bytes(404, "没有这个资源。\n".encode("utf-8"), "text/plain; charset=utf-8")
                    return
                self._send_bytes(
                    200,
                    asset.read_bytes(),
                    content_type,
                    extra_headers={"Cache-Control": "no-cache"},
                )
                return

            self._send_bytes(404, "没有这个路径。\n".encode("utf-8"), "text/plain; charset=utf-8")
        except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
            self.close_connection = True

    def _read_body(self, limit=MAX_POST_BYTES):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = -1
        if length < 0 or length > limit:
            return None
        return self.rfile.read(length) if length > 0 else b""

    def _parse_json(self, raw):
        if not raw:
            return {}
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON 正文须为对象")
        return data

    def do_POST(self):
        path = urllib.parse.urlsplit(self.path).path
        service = App.service
        try:
            raw_bytes = self._read_body()
            if raw_bytes is None:
                if path in ("/drive", "/api/control"):
                    service.on_drive("stop")
                self._send_json(400, {"error": "请求正文长度超出限制，已停车。"})
                return

            if path == "/drive":
                self._handle_drive(service, raw_bytes)
                return

            if path == "/api/control":
                self._handle_control(service, raw_bytes)
                return

            if path == "/api/gimbal":
                self._handle_gimbal(service, raw_bytes)
                return

            if path == "/api/speed":
                self._handle_speed(service, raw_bytes)
                return

            if path == "/api/quality":
                self._handle_quality(service, raw_bytes)
                return

            self._send_json(404, {"error": "没有这个接口。"})
        except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
            self.close_connection = True

    def _handle_drive(self, service, raw_bytes):
        content_type = self.headers.get("Content-Type", "").lower()
        text = raw_bytes.decode("utf-8", "replace").strip()
        if "json" in content_type or text.startswith("{"):
            try:
                payload = self._parse_json(raw_bytes)
                if "throttle" in payload or "steer" in payload:
                    throttle = _finite_opt(payload, "throttle") or 0.0
                    steer = _finite_opt(payload, "steer") or 0.0
                    speed = _finite_opt(payload, "speed")
                    service.on_vector(throttle, steer, speed=speed)
                else:
                    action = str(payload.get("action", "")).strip().lower()
                    speed = _finite_opt(payload, "speed")
                    service.on_drive(action, speed=speed)
            except CameraUnavailable:
                self._send_json(503, {"error": "摄像头没有新画面，保持停车。"})
                return
            except (ValueError, json.JSONDecodeError):
                service.on_drive("stop")
                self._send_json(400, {"error": "无效行驶指令，已停车。"})
                return
            self._send_json(200, {"ok": True, "drive": service.status()["drive"]})
            return

        if len(raw_bytes) > 32:
            service.on_drive("stop")
            self._send_bytes(400, "指令无法识别，已停车。\n".encode("utf-8"), "text/plain; charset=utf-8")
            return
        raw = text.lower()
        try:
            service.on_drive(raw)
        except CameraUnavailable:
            self._send_bytes(503, "摄像头没有新画面，保持停车。\n".encode("utf-8"), "text/plain; charset=utf-8")
            return
        except ValueError:
            service.on_drive("stop")
            self._send_bytes(400, "无效指令，已停车。\n".encode("utf-8"), "text/plain; charset=utf-8")
            return
        self._send_bytes(200, b"ok\n", "text/plain; charset=utf-8")

    def _handle_control(self, service, raw_bytes):
        try:
            payload = self._parse_json(raw_bytes)
            if "base_speed" in payload and payload["base_speed"] is not None:
                service.on_speed(validate_speed(_finite_opt(payload, "base_speed")))
            gimbal_info = service.on_gimbal(
                dpan=_finite_opt(payload, "dpan"),
                dtilt=_finite_opt(payload, "dtilt"),
                pan=_finite_opt(payload, "pan"),
                tilt=_finite_opt(payload, "tilt"),
                center=bool(payload.get("center", False)),
                reverse_pan=_bool_opt(payload, "reverse_pan"),
                reverse_tilt=_bool_opt(payload, "reverse_tilt"),
            )
            has_drive = any(k in payload for k in ("throttle", "steer", "action"))
            if has_drive:
                speed = _finite_opt(payload, "speed")
                if "action" in payload and payload["action"] is not None:
                    action = str(payload["action"]).strip().lower()
                    service.on_drive(action, speed=speed)
                else:
                    throttle = _finite_opt(payload, "throttle") or 0.0
                    steer = _finite_opt(payload, "steer") or 0.0
                    service.on_vector(throttle, steer, speed=speed)
        except CameraUnavailable:
            self._send_json(
                503,
                {
                    "ok": False,
                    "error": "摄像头没有新画面，保持停车。",
                    "drive": service.drive.snapshot(),
                    "gimbal": service.on_gimbal(),
                    "camera_ready": False,
                },
            )
            return
        except (ValueError, json.JSONDecodeError) as error:
            service.on_drive("stop")
            self._send_json(400, {"ok": False, "error": f"控制参数无效：{error}"})
            return

        with service.motor_lock:
            drive_info = service.drive.snapshot()
        self._send_json(
            200,
            {
                "ok": True,
                "drive": drive_info,
                "gimbal": gimbal_info,
                "camera_ready": service.broker.ready(),
            },
        )

    def _handle_gimbal(self, service, raw_bytes):
        try:
            payload = self._parse_json(raw_bytes)
            info = service.on_gimbal(
                dpan=_finite_opt(payload, "dpan"),
                dtilt=_finite_opt(payload, "dtilt"),
                pan=_finite_opt(payload, "pan"),
                tilt=_finite_opt(payload, "tilt"),
                center=bool(payload.get("center", False)),
                reverse_pan=_bool_opt(payload, "reverse_pan"),
                reverse_tilt=_bool_opt(payload, "reverse_tilt"),
            )
        except (ValueError, json.JSONDecodeError) as error:
            self._send_json(400, {"ok": False, "error": f"云台参数无效：{error}"})
            return
        self._send_json(200, {"ok": True, "gimbal": info})

    def _handle_speed(self, service, raw_bytes):
        try:
            payload = self._parse_json(raw_bytes)
            speed = _finite_opt(payload, "speed")
            if speed is None:
                raise ValueError("缺少 speed")
            drive_info = service.on_speed(validate_speed(speed))
        except (ValueError, json.JSONDecodeError) as error:
            self._send_json(400, {"ok": False, "error": f"速度设置无效：{error}"})
            return
        self._send_json(200, {"ok": True, "drive": drive_info})

    def _handle_quality(self, service, raw_bytes):
        try:
            payload = self._parse_json(raw_bytes)
            quality = _finite_opt(payload, "quality")
            if quality is None:
                raise ValueError("缺少 quality")
            service.broker.set_quality(int(round(quality)))
        except (ValueError, json.JSONDecodeError) as error:
            self._send_json(400, {"ok": False, "error": f"画质参数无效：{error}"})
            return
        self._send_json(200, {"ok": True, "quality": service.broker.quality})

    def _send_json(self, code, data):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._send_bytes(code, body, "application/json; charset=utf-8", extra_headers={"Cache-Control": "no-store"})

    def _send_bytes(self, code, body, content_type, extra_headers=None):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if extra_headers:
            for key, value in extra_headers.items():
                self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def log_error(self, fmt, *args):
        if fmt.startswith("Request timed out"):
            return
        super().log_error(fmt, *args)

    def log_message(self, fmt, *args):
        quiet = ("/stream", "/drive", "/api/control", "/api/gimbal", "/api/status", "/snapshot")
        raw_path = getattr(self, "path", "") or ""
        path = raw_path.split("?", 1)[0]
        if path in quiet and len(args) >= 2 and str(args[1]).startswith("2"):
            return
        super().log_message(fmt, *args)


def _init_gimbal(args, demo=False):
    if args.no_gimbal:
        return None
    driver = None
    if demo:
        driver = VirtualGimbalDriver()
    else:
        try:
            driver = PCA9685Driver()
        except OSError as error:
            print(f"云台 I2C 未启用或已被占用，仅启用行驶与画面：{error}", file=sys.stderr)
            return None
    gimbal = GimbalController(
        driver,
        pan_channel=args.pan_channel,
        tilt_channel=args.tilt_channel,
        pan_center=args.pan_center,
        tilt_center=args.tilt_center,
        pan_range=(args.pan_min, args.pan_max),
        tilt_range=(args.tilt_min, args.tilt_max),
        reverse_pan=not args.no_reverse_pan,
        reverse_tilt=not args.no_reverse_tilt,
    )
    gimbal.start(center_on_start=not demo)
    return gimbal


def run_car(args):
    width = args.width or 640
    height = args.height or 480
    fps = args.fps or 24
    camera = None
    motors = None
    gimbal = None
    server = None
    watchdog = None
    service = None
    try:
        gimbal = _init_gimbal(args, demo=args.demo)
        if args.demo:
            motors = VirtualMotors()
            camera = DemoCamera(width, height, motors, gimbal, fps=fps)
        else:
            try:
                from common.camera import Camera
                from common.motors import Motors
            except ImportError as error:
                raise SystemExit(
                    "树莓派端需要 python3-opencv 和 python3-rpi.gpio。\n"
                    f"导入失败：{error}"
                ) from error
            camera = Camera(
                width,
                height,
                rotate=args.rotate,
                mirror=args.mirror,
                fps=fps,
                device=args.device,
            )
            motors = Motors()

        service = CarService(
            motors,
            DriveState(speed=args.speed, watchdog=args.watchdog),
            gimbal=gimbal,
            quality=args.quality,
            max_fps=fps,
            demo=args.demo,
        )
        App.service = service
        server = ReuseServer(("0.0.0.0", args.port), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        watchdog = threading.Thread(target=service.watchdog, daemon=True)
        watchdog.start()

        address = "127.0.0.1" if args.demo else (local_ip() or "小车IP")
        mode_tag = "演示模式" if args.demo else "实车模式"
        gimbal_tag = (
            f"云台 PW{args.pan_channel}/PW{args.tilt_channel} 已就绪"
            if gimbal is not None
            else "云台未启用"
        )
        print(f"[{mode_tag}] 手动控制已启动，占空比 {args.speed}%，{args.watchdog:.1f} 秒失联停车，{gimbal_tag}。")
        print(f"网页座舱：http://{address}:{args.port}/")
        print(f"桌面窗口：python3 extensions/manual/desktop.py {address}:{args.port}")
        print("按 Ctrl+C 停车并退出。", flush=True)
        service.capture_loop(camera)
    finally:
        if service is not None:
            service.shutdown()
        if watchdog is not None:
            watchdog.join(timeout=1)
        if server is not None:
            server.shutdown()
            server.server_close()
        if gimbal is not None:
            gimbal.close()
        if motors is not None:
            motors.close()
        if camera is not None:
            camera.close()
        if motors is not None:
            print("手动控制已退出，电机与云台已安全关闭。", flush=True)


def self_test():
    class FakeMotors:
        def __init__(self):
            self.commands = []

        def set_signed(self, left, right):
            self.commands.append((int(left), int(right)))

        def stop(self):
            self.set_signed(0, 0)

        def close(self):
            self.stop()

    motors = FakeMotors()
    vdriver = VirtualGimbalDriver()
    gimbal = GimbalController(vdriver, slew_rate=300.0)
    gimbal.start(center_on_start=False)
    service = CarService(motors, DriveState(speed=25, watchdog=0.2), gimbal=gimbal)
    App.service = service
    server = ReuseServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    watchdog = threading.Thread(target=service.watchdog, daemon=True)
    watchdog.start()

    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)

    def req(method, path, body=None, headers=None):
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, data

    def post_text(text):
        return req("POST", "/drive", body=text.encode("utf-8"))

    def post_json(path, obj):
        return req(
            "POST",
            path,
            body=json.dumps(obj).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )

    try:
        jpeg = b"\xff\xd8" + b"jpeg-body" + b"\xff\xd9"
        # 无画面时拒绝行驶，允许停车与云台查询
        assert post_text("forward")[0] == 503
        assert post_text("stop")[0] == 200
        assert req("GET", "/snapshot")[0] == 503

        service.note_camera_frame(jpeg, size=(640, 480))
        status, body = post_text("forward")
        assert status == 200 and body == b"ok\n"
        assert motors.commands == [(25, 25)]
        post_text("forward")
        assert motors.commands == [(25, 25)]

        # 组合游戏控制 + 鼠标云台（同一 HTTP/1.1 Keep-Alive 连接复用）
        status, body = post_json("/api/control", {"throttle": 1.0, "steer": 1.0, "dpan": 12.0, "dtilt": 8.0})
        assert status == 200
        parsed = json.loads(body.decode("utf-8"))
        assert parsed["drive"]["action"] == "forward_right"
        assert motors.commands[-1][0] == 25 and 0 < motors.commands[-1][1] < 25
        assert parsed["gimbal"]["target_pan"] == 92.0
        assert parsed["gimbal"]["target_tilt"] == 18.0

        # 动态改档位速度与云台回中
        status, body = post_json("/api/speed", {"speed": 35})
        assert status == 200 and json.loads(body)["drive"]["speed"] == 35
        status, body = post_json("/api/gimbal", {"center": True})
        assert status == 200 and json.loads(body)["gimbal"]["target_pan"] == 80.0

        # 非法指令立即停车
        status, _ = post_text("fly")
        assert status == 400
        assert motors.commands[-1] == (0, 0)

        # 看门狗超时停车
        service.note_camera_frame(jpeg, size=(640, 480))
        post_text("left")
        assert motors.commands[-1] == (-35, 35)
        time.sleep(0.35)
        assert motors.commands[-1] == (0, 0)

        # /stream、/snapshot、/api/status、/ 验证
        service.note_camera_frame(jpeg, size=(640, 480))
        assert req("GET", "/snapshot") == (200, jpeg)
        status, info_raw = req("GET", "/api/status")
        assert status == 200
        info = json.loads(info_raw.decode("utf-8"))
        assert info["camera"]["ready"] is True and info["gimbal"]["available"] is True

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/stream", timeout=2) as response:
            data = b""
            deadline = time.monotonic() + 2
            while b"\xff\xd9" not in data and time.monotonic() < deadline:
                data += response.read1(256)
        frames, _rest = extract(data)
        assert frames == [jpeg]

        # 相机失效强制停车与 503 拒单
        assert post_text("right")[0] == 200
        assert service.note_camera_failure() is True
        assert motors.commands[-1] == (0, 0)
        assert service.note_camera_failure() is False
        assert service.latest_jpeg() is None
        assert post_text("right")[0] == 503
        assert post_json("/api/control", {"throttle": 1, "steer": 0})[0] == 503
        assert motors.commands[-1] == (0, 0)

        # 过期帧拒绝行驶
        service.note_camera_frame(jpeg, service.drive.now() - FRAME_TIMEOUT)
        assert service.latest_jpeg() is None
        assert post_text("right")[0] == 503

        service.note_camera_frame(jpeg)
        assert post_text("right")[0] == 200
    finally:
        conn.close()
        service.shutdown()
        watchdog.join(timeout=1)
        gimbal.close()
        server.shutdown()
        server.server_close()
    print("手动控制服务自测通过")


def parse_args(argv):
    parser = argparse.ArgumentParser(description="小车摄像头远程游戏式控制与网页座舱服务")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--speed", type=int, default=25, help="初始占空比 1～40，默认 25")
    parser.add_argument("--watchdog", type=float, default=0.7, help="失联多少秒后停车")
    parser.add_argument("--width", type=int, default=None)
    parser.add_argument("--height", type=int, default=None)
    parser.add_argument("--fps", type=int, default=24, help="摄像头与推流目标帧率，默认 24")
    parser.add_argument("--quality", type=int, default=72, help="JPEG 画质 30～95，默认 72")
    parser.add_argument("--device", type=int, default=0, help="USB 摄像头编号，默认 0")
    parser.add_argument("--rotate", type=int, choices=(0, 90, 180, 270), default=0)
    parser.add_argument("--mirror", action="store_true")
    parser.add_argument("--no-gimbal", action="store_true", help="禁用 PCA9685 云台控制")
    parser.add_argument("--pan-channel", type=int, choices=range(16), default=DEFAULT_PAN_CHANNEL)
    parser.add_argument("--tilt-channel", type=int, choices=range(16), default=DEFAULT_TILT_CHANNEL)
    parser.add_argument("--pan-center", type=float, default=DEFAULT_PAN_CENTER)
    parser.add_argument("--tilt-center", type=float, default=DEFAULT_TILT_CENTER)
    parser.add_argument("--pan-min", type=float, default=DEFAULT_PAN_RANGE[0])
    parser.add_argument("--pan-max", type=float, default=DEFAULT_PAN_RANGE[1])
    parser.add_argument("--tilt-min", type=float, default=DEFAULT_TILT_RANGE[0])
    parser.add_argument("--tilt-max", type=float, default=DEFAULT_TILT_RANGE[1])
    parser.add_argument("--no-reverse-pan", action="store_true", help="反转左右云台方向")
    parser.add_argument("--no-reverse-tilt", action="store_true", help="反转上下云台方向")
    parser.add_argument("--demo", action="store_true", help="无硬件交互式 3D 模拟演示模式")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("端口号必须在 1～65535 之间")
    if not math.isfinite(args.watchdog) or args.watchdog < 0.2:
        parser.error("失联停车时间不能短于 0.2 秒")
    if not 1 <= args.fps <= 60:
        parser.error("帧率必须在 1～60 之间")
    if not 30 <= args.quality <= 95:
        parser.error("画质必须在 30～95 之间")
    if args.pan_channel == args.tilt_channel:
        parser.error("左右轴与上下轴不能使用同一个通道")
    if not (0 <= args.pan_min < args.pan_max <= 180 and 0 <= args.tilt_min < args.tilt_max <= 180):
        parser.error("云台角度范围须满足 0 <= min < max <= 180")
    try:
        DriveState(speed=args.speed, watchdog=args.watchdog)
    except ValueError as error:
        parser.error(str(error))
    return args


def main(argv):
    if "--self-test" in argv:
        self_test()
        return 0
    args = parse_args(argv)
    signal.signal(signal.SIGTERM, terminate)
    run_car(args)
    return 0


def terminate(_signum, _frame):
    raise KeyboardInterrupt


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        raise SystemExit(130)
