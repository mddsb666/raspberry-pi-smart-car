import argparse
import fcntl
import os
import select
import signal
import subprocess
import threading
from contextlib import ExitStack
from pathlib import Path

from flask import Flask, jsonify, render_template, request
from werkzeug.serving import WSGIRequestHandler, make_server


ACTIONS = {
    "forward": "前进",
    "backward": "后退",
    "left": "左转",
    "right": "右转",
    "stop": "停车",
}
DUTY = "25"
DURATION_MS = "500"
DEFAULT_MOTOR = Path(__file__).resolve().parents[1] / "task12" / "drive"
IR_RECEIVER = Path("/dev/lirc0")


class Motor:
    def __init__(self, executable):
        self.executable = executable
        self.process = None
        self.closed = False
        self.lock = threading.Lock()

    def command(self, action):
        with self.lock:
            self._collect()
            if self.closed:
                return False
            if action == "stop":
                self._stop()
            elif self.executable is not None:
                if self.process is not None:
                    return False
                self.process = subprocess.Popen(
                    [self.executable, action, DUTY, DURATION_MS]
                )
            return True

    def _stop(self):
        if self.process is None:
            return
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
                subprocess.run([self.executable, "stop"], timeout=1, check=True)
        self.process = None

    def _collect(self):
        status = self.process.poll() if self.process is not None else None
        if status is None:
            return
        self.process = None
        if status != 0:
            self.closed = True
            print(f"电机程序异常退出（{status}），控制已锁定。", flush=True)

    def check(self):
        with self.lock:
            self._collect()

    def close(self):
        with self.lock:
            self.closed = True
            self._stop()


def create_app(motor):
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 1024
    driving = motor.executable is not None

    @app.get("/")
    def index():
        return render_template("index.html", actions=ACTIONS, driving=driving)

    @app.post("/api/action")
    def action():
        payload = request.get_json(silent=True)
        name = payload.get("action") if isinstance(payload, dict) else None
        if not isinstance(name, str) or name not in ACTIONS:
            return jsonify(error="无效的控制指令。"), 400
        try:
            if not motor.command(name):
                return jsonify(error="控制忙或已锁定。"), 409
        except (OSError, subprocess.SubprocessError):
            app.logger.exception("电机指令执行失败")
            return jsonify(error="电机指令执行失败。"), 503
        return jsonify(action=name, label=ACTIONS[name], driving=driving)

    return app


class TimedRequestHandler(WSGIRequestHandler):
    def setup(self):
        self.request.settimeout(3)
        super().setup()


def main():
    parser = argparse.ArgumentParser(description="树莓派小车 Wi-Fi 控制")
    parser.add_argument("--bind", default="127.0.0.1", help="监听地址")
    parser.add_argument("--port", type=int, default=8000, help="监听端口")
    parser.add_argument("--drive", action="store_true", help="启用电机")
    parser.add_argument("--motor", type=Path, default=DEFAULT_MOTOR, help="任务 12 的电机程序")
    args = parser.parse_args()
    executable = args.motor.resolve() if args.drive else None
    if executable is not None and not (executable.is_file() and os.access(executable, os.X_OK)):
        parser.error("找不到可执行的任务 12 电机程序。")

    stopping = False

    def request_stop(_signal, _frame):
        nonlocal stopping
        stopping = True

    for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(signum, request_stop)

    with ExitStack() as resources:
        if args.drive and IR_RECEIVER.exists():
            device = resources.enter_context(IR_RECEIVER.open("rb"))
            try:
                fcntl.flock(device, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                parser.error("红外遥控程序正在使用，先在运行它的终端按 Ctrl+C。")

        motor = Motor(executable)
        resources.callback(motor.close)
        server = make_server(args.bind, args.port, create_app(motor), threaded=True,
                             request_handler=TimedRequestHandler)
        resources.callback(server.server_close)
        server.socket.setblocking(False)
        server.timeout = 0
        mode = "实车模式" if args.drive else "观察模式"
        print(f"就绪 {mode} http://{args.bind}:{server.server_port}", flush=True)

        # select 先等待监听套接字，连接由请求线程处理，慢连接不阻塞主循环。
        while not stopping:
            if select.select([server], [], [], 0.1)[0] and not stopping:
                server.handle_request()
            motor.check()


if __name__ == "__main__":
    main()
