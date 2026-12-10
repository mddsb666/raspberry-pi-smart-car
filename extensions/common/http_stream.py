"""把最新一帧 JPEG 以 MJPEG 推给电脑。"""

import socket
import time
from http.server import ThreadingHTTPServer


class ReuseServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def respond_stream(handler, next_jpeg, should_stop):
    handler.send_response(200)
    handler.send_header("Age", "0")
    handler.send_header("Cache-Control", "no-cache, private")
    handler.send_header("Pragma", "no-cache")
    handler.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
    handler.end_headers()
    while not should_stop():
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
        except (BrokenPipeError, ConnectionResetError, OSError):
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

    ok, encoded = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ok:
        return None
    return encoded.tobytes()
