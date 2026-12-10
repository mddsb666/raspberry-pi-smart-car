import argparse
import fcntl
import os
import signal
from contextlib import ExitStack
from pathlib import Path

from bottle import Bottle, HTTPError, request, response, static_file
from werkzeug.serving import make_server

from task24.server import IR_RECEIVER, TimedRequestHandler
from task25.server import reserve_gimbal

from .index import Controls


HERE = Path(__file__).resolve().parent


def create_app(controls):
    app = Bottle()

    @app.get("/")
    def index():
        page = static_file("index.html", root=str(HERE))
        page.set_header("Cache-Control", "no-store")
        return page

    @app.get("/api/status")
    def status():
        response.set_header("Cache-Control", "no-store")
        return controls.status()

    def dispatch(handler):
        if request.content_length > 1024:
            response.status = 413
            return {"error": "指令长度超过限制。"}
        try:
            payload = request.json
        except HTTPError:
            payload = None
        action = payload.get("action") if isinstance(payload, dict) else None
        body, response.status = handler(action)
        return body

    @app.post("/api/action")
    def drive():
        return dispatch(controls.drive)

    @app.post("/api/pose")
    def pose():
        return dispatch(controls.pose)

    return app


def main():
    parser = argparse.ArgumentParser(description="任务 26 手机网页遥控")
    parser.add_argument("--bind", default="127.0.0.1", help="监听地址")
    parser.add_argument("--port", type=int, default=8080, help="监听端口")
    parser.add_argument("--live", action="store_true", help="启用车轮和云台")
    parser.add_argument("--motor", type=Path, default=HERE.parent / "task12" / "drive")
    parser.add_argument("--servo", type=Path, default=HERE.parent / "task25" / "servo_angle")
    args = parser.parse_args()
    motor = args.motor.resolve() if args.live else None
    servo = args.servo.resolve() if args.live else None
    if args.live and any(not (path.is_file() and os.access(path, os.X_OK)) for path in (motor, servo)):
        parser.error("实车模式需要可执行的车轮和舵机程序。")

    def exit_on_signal(_signum, _frame):
        raise KeyboardInterrupt

    for signum in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(signum, exit_on_signal)

    with ExitStack() as resources:
        if args.live:
            try:
                if IR_RECEIVER.exists():
                    ir = resources.enter_context(IR_RECEIVER.open("rb"))
                    fcntl.flock(ir, fcntl.LOCK_EX | fcntl.LOCK_NB)
                resources.enter_context(reserve_gimbal())
            except OSError as error:
                parser.error(f"无法独占控制接口，请确认之前的遥控服务已退出：{error}")
        controls = Controls(motor, servo)
        resources.callback(controls.close)
        server = resources.enter_context(make_server(
            args.bind, args.port, create_app(controls), threaded=True,
            request_handler=TimedRequestHandler,
        ))
        server.service_actions = controls.motor.check
        mode = "实车模式" if args.live else "观察模式"
        print(f"就绪 {mode} http://{args.bind}:{server.server_port}/", flush=True)
        try:
            server.serve_forever(poll_interval=0.1)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
