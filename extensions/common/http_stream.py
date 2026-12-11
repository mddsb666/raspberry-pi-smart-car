"""把最新一帧 JPEG 以低延迟 MJPEG 推给电脑或浏览器。"""

from collections import deque
import socket
import threading
import time
from http.server import ThreadingHTTPServer


class ReuseServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def get_request(self):
        conn, address = super().get_request()
        try:
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        return conn, address


class FrameBroker:
    """按需编码并基于条件变量广播最新帧，避免无观众时浪费 CPU 或重复发旧帧。"""

    def __init__(self, timeout=0.5, quality=72, encoder=None, now=time.monotonic):
        self.timeout = timeout
        self.quality = int(quality)
        self.encoder = encode_jpeg if encoder is None else encoder
        self.now = now
        self._cond = threading.Condition()
        self._frame = None
        self._jpeg = None
        self._jpeg_seq = 0
        self._seq = 0
        self._observed = None
        self._shape = (0, 0)
        self._subscribers = 0
        self._closed = False
        self._stamps = deque(maxlen=30)

    def set_quality(self, quality):
        quality = max(30, min(95, int(quality)))
        with self._cond:
            if quality != self.quality:
                self.quality = quality
                self._jpeg = None
                self._jpeg_seq = 0

    def publish_frame(self, frame, observed=None):
        stamp = self.now() if observed is None else observed
        shape = (int(frame.shape[1]), int(frame.shape[0])) if hasattr(frame, "shape") else (0, 0)
        with self._cond:
            if self._closed:
                return False
            was_ready = self._is_ready_locked()
            self._frame = frame
            self._jpeg = None
            self._jpeg_seq = 0
            self._seq += 1
            self._observed = stamp
            if shape[0] > 0:
                self._shape = shape
            self._stamps.append(stamp)
            self._cond.notify_all()
            return not was_ready

    def publish_jpeg(self, jpeg, observed=None, size=None):
        stamp = self.now() if observed is None else observed
        with self._cond:
            if self._closed:
                return False
            was_ready = self._is_ready_locked()
            self._frame = None
            self._seq += 1
            self._jpeg = jpeg
            self._jpeg_seq = self._seq
            self._observed = stamp
            if size is not None:
                self._shape = (int(size[0]), int(size[1]))
            self._stamps.append(stamp)
            self._cond.notify_all()
            return not was_ready

    def clear(self):
        with self._cond:
            self._frame = None
            self._jpeg = None
            self._jpeg_seq = 0
            self._observed = None
            self._stamps.clear()
            self._cond.notify_all()

    def close(self):
        with self._cond:
            self._closed = True
            self._frame = None
            self._jpeg = None
            self._observed = None
            self._cond.notify_all()

    def _is_ready_locked(self):
        return self._observed is not None and self.now() - self._observed < self.timeout

    def ready(self):
        with self._cond:
            return self._is_ready_locked()

    def subscribers(self):
        with self._cond:
            return self._subscribers

    def stats(self):
        with self._cond:
            ready = self._is_ready_locked()
            fps = 0.0
            if ready and len(self._stamps) >= 2:
                span = self._stamps[-1] - self._stamps[0]
                if span > 0:
                    fps = round((len(self._stamps) - 1) / span, 1)
            return {
                "ready": ready,
                "width": self._shape[0],
                "height": self._shape[1],
                "fps": fps,
                "viewers": self._subscribers,
                "quality": self.quality,
            }

    def _encode_locked_or_none(self):
        if not self._is_ready_locked():
            return None, self._seq
        if self._jpeg is not None and self._jpeg_seq == self._seq:
            return self._jpeg, self._seq
        frame = self._frame
        seq = self._seq
        quality = self.quality
        if frame is None:
            return None, seq
        # 编码在锁外执行，避免阻塞采集线程和状态读取。
        self._cond.release()
        try:
            jpeg = self.encoder(frame, quality=quality)
        finally:
            self._cond.acquire()
        if jpeg is not None and seq == self._seq and quality == self.quality and self._is_ready_locked():
            self._jpeg = jpeg
            self._jpeg_seq = seq
            return jpeg, seq
        if self._jpeg is not None and self._jpeg_seq == self._seq and self._is_ready_locked():
            return self._jpeg, self._seq
        return jpeg if self._is_ready_locked() else None, seq

    def latest_jpeg(self):
        with self._cond:
            jpeg, _seq = self._encode_locked_or_none()
            return jpeg

    def enter_stream(self):
        with self._cond:
            self._subscribers += 1

    def leave_stream(self):
        with self._cond:
            self._subscribers = max(0, self._subscribers - 1)

    def wait_next_jpeg(self, last_seq, wait_timeout=0.25):
        with self._cond:
            if not self._closed and (self._seq == last_seq or not self._is_ready_locked()):
                self._cond.wait(timeout=wait_timeout)
            if self._closed or self._seq == last_seq or not self._is_ready_locked():
                return None, last_seq
            return self._encode_locked_or_none()


def respond_stream(handler, next_jpeg=None, should_stop=None, *, broker=None, max_fps=30):
    handler.send_response(200)
    handler.send_header("Age", "0")
    handler.send_header("Cache-Control", "no-cache, no-store, private")
    handler.send_header("Pragma", "no-cache")
    handler.send_header("X-Accel-Buffering", "no")
    handler.send_header("Connection", "close")
    handler.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
    handler.end_headers()
    stop_check = (lambda: False) if should_stop is None else should_stop
    min_interval = (1.0 / max_fps) if max_fps and max_fps > 0 else 0.0

    if broker is not None:
        broker.enter_stream()
        last_seq = 0
        last_sent = 0.0
        try:
            while not stop_check():
                jpeg, seq = broker.wait_next_jpeg(last_seq, wait_timeout=0.25)
                if not jpeg:
                    continue
                last_seq = seq
                if min_interval > 0:
                    elapsed = time.monotonic() - last_sent
                    if elapsed < min_interval:
                        time.sleep(min_interval - elapsed)
                packet = (
                    b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                    + str(len(jpeg)).encode()
                    + b"\r\n\r\n"
                    + jpeg
                    + b"\r\n"
                )
                try:
                    handler.wfile.write(packet)
                    handler.wfile.flush()
                    last_sent = time.monotonic()
                except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
                    break
        finally:
            broker.leave_stream()
        return

    while not stop_check():
        jpeg = next_jpeg()
        if not jpeg:
            time.sleep(0.05)
            continue
        packet = (
            b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
            + str(len(jpeg)).encode()
            + b"\r\n\r\n"
            + jpeg
            + b"\r\n"
        )
        try:
            handler.wfile.write(packet)
            handler.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
            break
        time.sleep(1 / 15)


def local_ip():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.168.1.1", 80))
        return sock.getsockname()[0]
    except OSError:
        return None
    finally:
        sock.close()


def encode_jpeg(frame, quality=70):
    import cv2

    ok, encoded = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
    if not ok:
        return None
    return encoded.tobytes()
