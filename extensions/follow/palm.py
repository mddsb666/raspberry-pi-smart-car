"""用 MediaPipe 轻量模型定位画面中的手掌。"""

import cv2
import numpy as np


INPUT_SIZE = 192
CONFIDENCE_LOGIT = np.log(0.75 / 0.25)


def anchor_centers(size, repeats):
    coords = (np.arange(size, dtype=np.float32) + 0.5) / size
    x, y = np.meshgrid(coords, coords)
    return np.repeat(np.stack((x, y), axis=-1).reshape(-1, 2), repeats, axis=0)


# 参考 OpenCV Zoo 中模型的 SSD 锚点顺序。
ANCHORS = np.concatenate((anchor_centers(24, 2), anchor_centers(12, 6)))


class PalmDetector:
    def __init__(self, model_path):
        from tflite_runtime.interpreter import Interpreter

        self.model = Interpreter(model_path=str(model_path), num_threads=3)
        self.model.allocate_tensors()
        self.input = self.model.get_input_details()[0]["index"]
        outputs = sorted(self.model.get_output_details(), key=lambda info: info["shape"][-1], reverse=True)
        self.boxes, self.scores = (info["index"] for info in outputs)

    def __call__(self, frame):
        height, width = frame.shape[:2]
        scale = INPUT_SIZE / max(width, height)
        resized_width = max(1, round(width * scale))
        resized_height = max(1, round(height * scale))
        left_pad = (INPUT_SIZE - resized_width) // 2
        top_pad = (INPUT_SIZE - resized_height) // 2
        resized = cv2.resize(frame, (resized_width, resized_height))
        image = cv2.copyMakeBorder(
            resized, top_pad, INPUT_SIZE - resized_height - top_pad,
            left_pad, INPUT_SIZE - resized_width - left_pad, cv2.BORDER_CONSTANT,
        )
        rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB).astype(np.float32) / 255
        self.model.set_tensor(self.input, rgb[np.newaxis, ...])
        self.model.invoke()
        boxes = self.model.get_tensor(self.boxes)
        logits = self.model.get_tensor(self.scores)

        index = int(np.argmax(logits[0, :, 0]))
        score = logits[0, index, 0]
        if not np.isfinite(score) or score < CONFIDENCE_LOGIT:
            return None, None, 0, None, None

        fitted = boxes[0, index, :4]
        if not np.all(np.isfinite(fitted)):
            return None, None, 0, None, None
        center = (fitted[:2] + ANCHORS[index] * INPUT_SIZE - (left_pad, top_pad)) / scale
        half_size = fitted[2:] / (2 * scale)
        x0, y0 = np.rint(center - half_size).astype(int)
        x1, y1 = np.rint(center + half_size).astype(int)
        if not (0 <= x0 < x1 < width and 0 <= y0 < y1 < height):
            return None, None, 0, None, None
        contour = np.array([[(x0, y0)], [(x1, y1)]], dtype=np.int32)
        cx = int((x0 + x1) // 2)
        cy = int((y0 + y1) // 2)
        area = int((x1 - x0) * (y1 - y0))
        return cx, cy, area, None, contour
