"""从 MJPEG 字节流里取出完整 JPEG，并解析小车地址。不依赖 OpenCV。"""

import urllib.parse

MAX_BUFFER = 2_000_000


def parse_target(text, default_port):
    """接受 IP、IP:端口，或 http://IP:端口/路径。"""
    raw = text.strip()
    if not raw:
        raise SystemExit("请提供小车的 IP 地址。")
    if "://" in raw:
        parsed = urllib.parse.urlparse(raw)
        if not parsed.hostname:
            raise SystemExit("无法识别小车地址。")
        port = parsed.port or default_port
        if not 1 <= port <= 65535:
            raise SystemExit("端口号必须在 1～65535 之间。")
        return parsed.hostname, port
    if raw.count(":") == 1:
        host, port_text = raw.rsplit(":", 1)
        if host and port_text.isdigit():
            port = int(port_text)
            if not 1 <= port <= 65535:
                raise SystemExit("端口号必须在 1～65535 之间。")
            return host, port
    if ":" in raw or "/" in raw:
        raise SystemExit("请使用 IPv4 地址，例如 192.168.1.20。")
    return raw, default_port


def extract(buffer):
    """返回 (完整 JPEG 列表, 尚未收齐的剩余字节)。"""
    if len(buffer) > MAX_BUFFER:
        start = buffer.rfind(b"\xff\xd8")
        buffer = buffer[start:] if start >= 0 else b""
    frames = []
    while True:
        start = buffer.find(b"\xff\xd8")
        if start < 0:
            # 只留下可能被截断的标记首字节，避免把噪声留到下一包。
            if buffer.endswith(b"\xff"):
                return frames, b"\xff"
            return frames, b""
        end = buffer.find(b"\xff\xd9", start + 2)
        if end < 0:
            return frames, buffer[start:]
        frames.append(buffer[start:end + 2])
        buffer = buffer[end + 2:]


def self_test():
    payload = b"\xff\xd8" + b"frame-body" + b"\xff\xd9"
    stream = b"noise" + payload + b"tail" + payload
    buffer = b""
    frames = []
    for index in range(0, len(stream), 3):
        found, buffer = extract(buffer + stream[index:index + 3])
        frames.extend(found)
    found, buffer = extract(buffer)
    frames.extend(found)
    assert frames == [payload, payload]
    assert buffer == b""

    partial, rest = extract(b"xx\xff\xd8hello")
    assert partial == []
    assert rest == b"\xff\xd8hello"
    done, rest = extract(rest + b"\xff\xd9yy")
    assert done == [b"\xff\xd8hello\xff\xd9"]
    assert rest == b""
    kept, rest = extract(b"abc\xff")
    assert kept == [] and rest == b"\xff"
    assert parse_target("192.168.1.20", 8090) == ("192.168.1.20", 8090)
    assert parse_target("192.168.1.20:9000", 8090) == ("192.168.1.20", 9000)
    assert parse_target("http://192.168.1.20:9000/stream", 8090) == ("192.168.1.20", 9000)
    assert parse_target("http://10.0.0.8/stream", 8090) == ("10.0.0.8", 8090)
    print("画面分包自测通过")


if __name__ == "__main__":
    self_test()
