import argparse
import fcntl
import logging
import os
import signal
import subprocess
import threading
from contextlib import ExitStack
from pathlib import Path

from flask import Flask, jsonify, render_template, request
from werkzeug.serving import make_server


ACTIONS = {
    "up": ("上仰", (("tilt", 1),)),
    "left": ("左转", (("pan", 1),)),
    "center": ("回中", (("pan", 0), ("tilt", 0))),
    "right": ("右转", (("pan", -1),)),
    "down": ("下俯", (("tilt", -1),)),
}
AXES = {"pan": "左右轴", "tilt": "上下轴"}
ADJUSTMENT_ANGLES = {"pan": range(181), "tilt": range(0, 181, 10)}


def prepare_targets(pan_center, tilt_center, reversed_axes, calibrating):
    centers = {"pan": pan_center, "tilt": tilt_center}
    if calibrating:
        actions = {
            f"{axis}-{angle}": (f"{angle}°", ((axis, angle),))
            for axis, angles in ADJUSTMENT_ANGLES.items()
            for angle in angles
        }
        actions["center"] = ("回中", tuple(centers.items()))
    else:
        actions = {
            name: (label, tuple(
                (axis, max(0, min(180, centers[axis] + offset * 10
                                  * (-1 if axis in reversed_axes else 1))))
                for axis, offset in positions
            ))
            for name, (label, positions) in ACTIONS.items()
        }

    return actions


def reserve_gimbal():
    device = Path("/dev/i2c-1").open("rb")
    try:
        fcntl.flock(device, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        device.close()
        raise
    return device


class Gimbal:
    def __init__(self, channels, reversed_axes, executable, closing,
                 tilt_center=90, calibrating=False, pan_center=90):
        self.channels = channels
        self.executable = executable
        self.closing = closing
        self.lock = threading.Lock()
        self.actions = prepare_targets(pan_center, tilt_center, reversed_axes, calibrating)
        self.logger = logging.getLogger(__name__)

    def command(self, action):
        if not isinstance(action, str) or action not in self.actions:
            return {"error": "未知云台指令。"}, 400
        if not self.lock.acquire(blocking=False):
            return {"error": "云台正在调整，请等当前动作结束。"}, 409

        label, positions = self.actions[action]
        completed = []
        try:
            for axis, angle in positions:
                if self.closing.is_set():
                    return {"error": "服务正在退出。", "targets": completed}, 503
                channel = self.channels[axis]
                if self.executable is not None:
                    try:
                        subprocess.run(
                            [self.executable, "set-wide", str(channel), str(angle)],
                            timeout=12, check=True,
                        )
                    except (OSError, subprocess.SubprocessError):
                        self.logger.exception("向 PW%d 写入目标角度失败", channel)
                        try:
                            subprocess.run(
                                [self.executable, "off", str(channel)], timeout=2, check=True
                            )
                        except (OSError, subprocess.SubprocessError):
                            self.logger.exception("无法确认 PW%d 的输出已关闭", channel)
                        return {"error": f"PW{channel} 指令执行失败。", "targets": completed}, 503
                completed.append({"axis": AXES[axis], "channel": channel, "angle": angle})
            return {"label": label, "targets": completed, "moving": self.executable is not None}, 200
        finally:
            self.lock.release()

    def close(self):
        self.closing.set()
        with self.lock:
            pass


def create_app(channels, reversed_axes, executable, closing, tilt_center=90, calibrating=False,
               pan_center=90):
    app = Flask(__name__, template_folder=str(Path(__file__).resolve().with_name("templates")))
    app.config["MAX_CONTENT_LENGTH"] = 1024
    gimbal = Gimbal(channels, reversed_axes, executable, closing, tilt_center,
                    calibrating, pan_center)
    centers = {"pan": pan_center, "tilt": tilt_center}
    slider_centers = {
        axis: min(angles, key=lambda angle: abs(angle - centers[axis]))
        for axis, angles in ADJUSTMENT_ANGLES.items()
    }

    @app.get("/")
    def index():
        return render_template("index.html", actions=gimbal.actions, moving=executable is not None,
                               pan=channels["pan"], tilt=channels["tilt"],
                               calibrating=calibrating, axes=AXES,
                               angle_ranges=ADJUSTMENT_ANGLES,
                               slider_centers=slider_centers)

    @app.post("/api/pose")
    def pose():
        data = request.get_json(silent=True)
        action = data.get("action") if isinstance(data, dict) else None
        body, status = gimbal.command(action)
        return jsonify(body), status

    return app, gimbal.close


def main():
    parser = argparse.ArgumentParser(description="树莓派摄像头云台 Wi-Fi 控制")
    parser.add_argument("--bind", default="127.0.0.1", help="监听地址")
    parser.add_argument("--port", type=int, default=8001, help="监听端口")
    parser.add_argument("--pan-channel", type=int, choices=range(16), required=True, help="左右轴通道")
    parser.add_argument("--tilt-channel", type=int, choices=range(16), required=True, help="上下轴通道")
    parser.add_argument("--reverse-pan", action="store_true", help="反转左右轴方向")
    parser.add_argument("--reverse-tilt", action="store_true", help="反转上下轴方向")
    parser.add_argument("--pan-center", type=int, default=90, help="左右轴中位（0～180 度）")
    parser.add_argument("--tilt-center", type=int, default=90, help="上下轴中位（0～180 度）")
    parser.add_argument("--calibrate", action="store_true", help="显示逐轴手动调角滑杆")
    parser.add_argument("--move", action="store_true", help="启用实际舵机输出")
    parser.add_argument("--servo", type=Path, default=Path(__file__).with_name("servo_angle"),
                        help="舵机程序路径")
    args = parser.parse_args()
    if args.pan_channel == args.tilt_channel:
        parser.error("左右轴和上下轴须使用不同的通道。")
    if not (0 <= args.pan_center <= 180 and 0 <= args.tilt_center <= 180):
        parser.error("两轴中位须在 0～180 度之间。")
    executable = args.servo.resolve() if args.move else None
    if executable is not None and not (executable.is_file() and os.access(executable, os.X_OK)):
        parser.error("找不到可执行的舵机程序。")

    channels = {"pan": args.pan_channel, "tilt": args.tilt_channel}
    reversed_axes = {axis for axis in channels if getattr(args, f"reverse_{axis}")}
    app, wait_for_idle = create_app(channels, reversed_axes, executable, threading.Event(),
                                   tilt_center=args.tilt_center, calibrating=args.calibrate,
                                   pan_center=args.pan_center)

    def exit_on_signal(_signum, _frame):
        raise KeyboardInterrupt

    for signum in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(signum, exit_on_signal)

    with ExitStack() as resources:
        if executable is not None:
            try:
                resources.enter_context(reserve_gimbal())
            except OSError as error:
                parser.error(f"无法独占 I²C 接口，请确认另一云台程序已退出：{error}")
        resources.callback(wait_for_idle)
        server = resources.enter_context(make_server(args.bind, args.port, app, threaded=True))
        mode = "实物模式" if args.move else "观察模式"
        print(f"就绪 {mode} http://{args.bind}:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
