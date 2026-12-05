"""Emit 640x480 YUY2 frames for a single Windows camera stream."""
import json
import os
from pathlib import Path
import sys
import time

import cv2
import numpy as np
from linuxcam.segmentation import SelfieSegmentation, apply_background_blur


def read_config(path):
    return json.loads(path.read_text())


def open_camera(label):
    for name in sorted(Path("/sys/class/video4linux").glob("video*/name")):
        if name.read_text().strip() != label:
            continue
        cap = cv2.VideoCapture("/dev/" + name.parent.name, cv2.CAP_V4L2)
        if cap.isOpened():
            if label == "apple-isp":
                cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"NV12"))
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 2)
            return cap
        cap.release()
    return None


def fit(frame):
    h, w = frame.shape[:2]
    if (w, h) == (640, 480):
        return frame
    scale = min(640 / w, 480 / h)
    w, h = round(w * scale), round(h * scale)
    output = np.zeros((480, 640, 3), np.uint8)
    x, y = (640 - w) // 2, (480 - h) // 2
    output[y:y+h, x:x+w] = cv2.resize(frame, (w, h), interpolation=cv2.INTER_AREA)
    return output


def main():
    source_file = Path(os.environ["CAMERA_SOURCE_CONFIG"])
    settings_file = Path.home() / ".config/blurcam/config.json"
    cache = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    model_file = cache / "blurcam/onnx/model.onnx"
    cap = model = label = None
    next_check = 0
    black = np.zeros((480, 640, 3), np.uint8)
    try:
        while True:
            start = time.monotonic()
            if start >= next_check:
                next_check = start + 0.5
                try:
                    chosen = read_config(source_file)["blur_camera"]
                    settings = read_config(settings_file)
                    strength = int(settings["blur"])
                    threshold = float(settings.get("threshold", 0.5))
                except (OSError, KeyError, ValueError, TypeError):
                    chosen = "off"
                if chosen != label and cap is not None:
                    cap.release()
                    cap = None
                label = chosen
                if label != "off" and cap is None:
                    cap = open_camera(label)
            frame = black
            if cap is not None:
                ok, captured = cap.read()
                if ok:
                    frame = fit(captured)
                    if strength > 1:
                        if model is None:
                            model = SelfieSegmentation(str(model_file))
                        mask = model.get_mask(frame, threshold=threshold)
                        frame = apply_background_blur(frame, mask, strength)
                else:
                    cap.release()
                    cap = None
            packed = cv2.cvtColor(frame, cv2.COLOR_BGR2YUV_YUY2)
            sys.stdout.buffer.write(memoryview(packed))
            sys.stdout.buffer.flush()
            time.sleep(max(0, start + 1 / 30 - time.monotonic()))
    finally:
        if cap is not None:
            cap.release()


if __name__ == "__main__":
    try:
        main()
    except BrokenPipeError:
        pass
