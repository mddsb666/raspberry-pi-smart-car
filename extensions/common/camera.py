"""打开小车摄像头。优先使用 Bookworm 上的 CSI 摄像头，否则用 USB 摄像头。"""

import sys

import cv2


def add_camera_args(parser):
    parser.add_argument("--width", type=int, default=None, help="画面宽度，默认由程序决定")
    parser.add_argument("--height", type=int, default=None, help="画面高度，默认由程序决定")
    parser.add_argument("--fps", type=int, default=None, help="目标帧率，默认由程序决定")
    parser.add_argument("--device", type=int, default=0, help="USB 摄像头编号，默认 0 (/dev/video0)")
    parser.add_argument("--rotate", type=int, choices=(0, 90, 180, 270), default=0,
                        help="顺时针旋转画面，摄像头装反时使用")
    parser.add_argument("--mirror", action="store_true", help="左右镜像。打开后，画面右侧仍表示小车应向右转")


def rotate_frame(frame, degrees):
    if degrees == 90:
        return cv2.rotate(frame, cv2.ROTATE_90_CLOCKWISE)
    if degrees == 180:
        return cv2.rotate(frame, cv2.ROTATE_180)
    if degrees == 270:
        return cv2.rotate(frame, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return frame


class Camera:
    def __init__(self, width, height, rotate=0, mirror=False, fps=None, device=0):
        if width < 160 or height < 120:
            raise SystemExit("画面宽高太小。")
        if fps is not None and not 1 <= fps <= 60:
            raise SystemExit("帧率必须在 1～60 之间。")
        self.width = width
        self.height = height
        self.rotate = rotate
        self.mirror = mirror
        self.fps = fps
        self.device = device
        self._picam = None
        self._cap = None
        if not self._try_picamera():
            self._try_opencv()

    def _try_picamera(self):
        try:
            from picamera2 import Picamera2
        except ImportError:
            return False
        camera = None
        try:
            camera = Picamera2()
            kwargs = {
                "main": {"size": (self.width, self.height), "format": "RGB888"},
                "buffer_count": 2,
            }
            if self.fps:
                frame_us = max(16666, int(round(1_000_000 / self.fps)))
                kwargs["controls"] = {"FrameDurationLimits": (frame_us, frame_us)}
            config = camera.create_video_configuration(**kwargs)
            camera.configure(config)
            pixel_format = camera.camera_configuration()["main"]["format"]
            if pixel_format != "RGB888":
                raise RuntimeError(f"请求 RGB888 后摄像头实际输出 {pixel_format}")
            camera.start()
        except Exception as error:
            if camera is not None:
                try:
                    camera.close()
                except Exception:
                    pass
            print(f"CSI 摄像头不可用，改试 USB 摄像头：{error}", file=sys.stderr)
            return False
        self._picam = camera
        fps_text = f" @{self.fps}fps" if self.fps else ""
        print(f"已打开 CSI 摄像头，{self.width}×{self.height}{fps_text}。")
        return True

    def _try_opencv(self):
        backend = cv2.CAP_V4L2 if sys.platform.startswith("linux") else cv2.CAP_ANY
        capture = cv2.VideoCapture(self.device, backend)
        if sys.platform.startswith("linux"):
            capture.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        capture.set(cv2.CAP_PROP_CONVERT_RGB, 1)
        capture.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
        capture.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
        if self.fps:
            capture.set(cv2.CAP_PROP_FPS, self.fps)
        capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        if not capture.isOpened():
            capture.release()
            raise SystemExit(
                "打不开摄像头。官方 CSI 摄像头需要 python3-picamera2；"
                f"USB 摄像头应出现在 /dev/video{self.device}。请先停下其他占用摄像头的程序。"
            )
        self._cap = capture
        fps_text = f" @{self.fps}fps" if self.fps else ""
        print(f"已打开 USB 摄像头，请求分辨率 {self.width}×{self.height}{fps_text}。")

    def read(self):
        if self._picam is not None:
            frame = self._picam.capture_array()
            # picamera2 的 RGB888 在内存里按 BGR 排列，OpenCV 可以直接使用。
        else:
            ok, frame = self._cap.read()
            if not ok:
                return None
        if frame is None or frame.ndim != 3 or frame.shape[2] not in (3, 4):
            return None
        if frame.shape[2] == 4:
            frame = frame[:, :, :3]
        frame = rotate_frame(frame, self.rotate)
        if self.mirror:
            frame = cv2.flip(frame, 1)
        return frame

    def close(self):
        if self._picam is not None:
            self._picam.stop()
            self._picam.close()
            self._picam = None
        if self._cap is not None:
            self._cap.release()
            self._cap = None
