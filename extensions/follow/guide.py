"""根据目标在画面中的位置决定左右轮速度。不接触摄像头和 GPIO。"""

import json
from pathlib import Path

COLOR_FIELDS = ("hsv_lower", "hsv_upper")
MOTION_FIELDS = (
    "min_area_ratio",
    "max_area_ratio",
    "deadzone",
    "speed",
    "stop_distance_cm",
)


def load_config(path, *, uses_color=True):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    color_fields = COLOR_FIELDS if uses_color else ()
    missing = [key for key in color_fields + MOTION_FIELDS if key not in data]
    if missing:
        raise SystemExit("跟随配置缺少字段：" + "、".join(missing))
    config = dict(data)
    for key in color_fields:
        values = [int(item) for item in config[key]]
        if len(values) != 3:
            raise SystemExit(f"{key} 必须是三个整数。")
        config[key] = values
    config["speed"] = int(config["speed"])
    if not 1 <= config["speed"] <= 40:
        raise SystemExit("配置里的速度必须在 1～40 之间。")
    if not 0 <= config["deadzone"] < 1:
        raise SystemExit("死区必须在 0 到 1 之间。")
    if config["min_area_ratio"] >= config["max_area_ratio"]:
        raise SystemExit("最小面积比必须小于最大面积比。")
    return config


def save_hsv(path, lower, upper):
    file_path = Path(path)
    config = json.loads(file_path.read_text(encoding="utf-8"))
    config["hsv_lower"] = [int(value) for value in lower]
    config["hsv_upper"] = [int(value) for value in upper]
    file_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")


def decide(cx, area, frame_width, frame_height, distance_cm, config, target_label="蓝卡"):
    """返回 (左轮速度, 右轮速度, 说明)。速度只向前或为零，不会为了跟随而后退。"""
    speed = config["speed"]
    if cx is None:
        return 0, 0, f"没有看到{target_label}，停车"
    ratio = area / float(frame_width * frame_height)
    if ratio < config["min_area_ratio"]:
        return 0, 0, f"{target_label}太小，停车"
    if ratio >= config["max_area_ratio"]:
        return 0, 0, f"{target_label}太近，停车"
    if distance_cm is not None and distance_cm < config["stop_distance_cm"]:
        return 0, 0, f"超声波 {distance_cm:.0f} 厘米，停车"

    error = (cx - frame_width / 2) / (frame_width / 2)
    deadzone = config["deadzone"]
    if abs(error) <= deadzone:
        return speed, speed, f"{target_label}在中间，前进"

    amount = (abs(error) - deadzone) / (1 - deadzone)
    inner = int(round(speed * (1 - amount)))
    if error > 0:
        return speed, inner, f"{target_label}在右侧，右转"
    return inner, speed, f"{target_label}在左侧，左转"


def self_test():
    config = {
        "hsv_lower": [95, 70, 40],
        "hsv_upper": [135, 255, 255],
        "min_area_ratio": 0.02,
        "max_area_ratio": 0.45,
        "deadzone": 0.18,
        "speed": 25,
        "stop_distance_cm": 30,
    }
    width, height = 640, 480
    visible = 0.10 * width * height

    assert decide(None, 0, width, height, None, config)[:2] == (0, 0)
    assert decide(320, 0.001 * width * height, width, height, None, config)[:2] == (0, 0)
    assert decide(320, 0.50 * width * height, width, height, None, config)[:2] == (0, 0)
    assert decide(320, visible, width, height, 20, config)[:2] == (0, 0)

    left, right, text = decide(320, visible, width, height, None, config)
    assert (left, right) == (25, 25), (left, right, text)
    assert "前进" in text

    left, right, text = decide(520, visible, width, height, 80, config)
    assert left == 25 and right < left, (left, right, text)
    assert "右" in text

    left, right, text = decide(120, visible, width, height, None, config)
    assert right == 25 and left < right, (left, right, text)
    assert "左" in text

    # 刚超出死区时两轮仍应接近，避免一偏就急转。
    edge = int(width / 2 + config["deadzone"] * width / 2) + 2
    left, right, _text = decide(edge, visible, width, height, None, config)
    assert left == 25 and right >= 20, (left, right, edge)

    shipped = load_config(Path(__file__).with_name("blue_card.json"))
    assert shipped["speed"] == 25
    assert shipped["stop_distance_cm"] == 30
    print("跟随决策自测通过")


if __name__ == "__main__":
    self_test()
