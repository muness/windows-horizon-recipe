#!/usr/bin/env python3
"""Run BlurCam with an NV12 output compatible with the VM's USB camera."""
import os
from pathlib import Path
import resource
import socket
import struct
import subprocess
import sys
import time

import cv2
import numpy as np


_GAMMA_LIFT = np.array([min(255, round(((i / 255.0) ** (1.0 / 1.4)) * 255.0)) for i in range(256)], dtype=np.uint8)
_MASK_CLOSE_KERNEL = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))


def _denoise_camera_frame(frame):
    """Remove raw ISP salt-and-pepper impulse noise while preserving sharp edges."""
    cleaned = cv2.medianBlur(frame, 3)
    return cv2.bilateralFilter(cleaned, 5, 25, 25)


def _stabilize_segmentation(cls):
    """Use anti-aliased INTER_AREA resize, low-light gamma lift, and hole closing for masks."""
    def get_mask(self, frame, threshold=0.5):
        resized = cv2.resize(frame, (self.input_width, self.input_height), interpolation=cv2.INTER_AREA)
        if float(resized.mean()) < 105.0:
            resized = cv2.LUT(resized, _GAMMA_LIFT)
        rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        batched = np.expand_dims(np.transpose(rgb, (2, 0, 1)), axis=0)
        mask = self.session.run([self.output_name], {self.input_name: batched})[0][0]
        if len(mask.shape) == 3:
            mask = mask[0]
        # Fill small dark shadow dropouts (e.g. mouth/chin/neck in backlit rooms) before upscaling.
        binary = (mask > threshold).astype(np.uint8) * 255
        closed = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, _MASK_CLOSE_KERNEL)
        h, w = frame.shape[:2]
        smooth = cv2.resize(closed.astype(np.float32) / 255.0, (w, h), interpolation=cv2.INTER_LINEAR)
        return cv2.GaussianBlur(smooth, (11, 11), 0)

    cls.get_mask = get_mask


def _pack_nv12(frame, conversion):
    planar = cv2.cvtColor(frame, conversion).reshape(-1)
    pixels = frame.shape[0] * frame.shape[1]
    quarter = pixels // 4
    output = np.empty(pixels + 2 * quarter, dtype=np.uint8)
    output[:pixels] = planar[:pixels]
    output[pixels::2] = planar[pixels:pixels + quarter]
    output[pixels + 1::2] = planar[pixels + quarter:]
    return output


def _screenferry(width, height):
    """Filter packed NV12 on a private socket. No camera, daemon or download."""
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if (not 0 < width <= 1920 or not 0 < height <= 1920 or width % 2 or height % 2
            or width * height > 1920 * 1080):
        raise ValueError("Invalid Screenferry NV12 dimensions")

    from linuxcam.segmentation import SelfieSegmentation, apply_background_blur

    # Explicitly use the prefetched model. Physical camera settings (including
    # the visually unblurred 'blur: 1' preset) never affect this route.
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    model = cache / "blurcam/onnx/model.onnx"
    if not model.is_file():
        raise FileNotFoundError("Prefetch the BlurCam model with --download-model")
    segmenter = SelfieSegmentation(str(model))
    packed = np.empty((height * 3 // 2, width), dtype=np.uint8)
    with socket.socket(fileno=0) as channel:
        channel.sendall(struct.pack("!4sHH", b"BC12", width, height))
        while True:
            received = channel.recv_into(packed, packed.nbytes, socket.MSG_WAITALL)
            if not received:
                return
            if received != packed.nbytes:
                raise EOFError("Truncated Screenferry frame")
            frame = cv2.cvtColor(packed, cv2.COLOR_YUV2BGR_NV12)
            mask = segmenter.get_mask(frame, threshold=0.5)
            if (mask.shape != (height, width) or not 0 <= mask.min() < 1
                    or not mask.max() <= 1):
                raise ValueError("Invalid or entirely foreground BlurCam mask")
            filtered = apply_background_blur(frame, mask, blur_strength=151)
            channel.sendall(_pack_nv12(filtered, cv2.COLOR_BGR2YUV_I420))


class SwitchingCapture:
    """Switch physical inputs while BlurCam keeps the virtual output open."""

    def __init__(self, _initial_device):
        self.capture = None
        self.device = None
        self.selection = None
        self.properties = {}
        self.next_check = 0.0

    def set(self, key, value):
        self.properties[key] = value
        return True

    def isOpened(self):
        # Keep the daemon reading so it can recover when a source is plugged in.
        return True

    def release(self):
        if self.capture is not None:
            self.capture.release()
        self.capture = None
        self.device = None

    def selected_input(self):
        try:
            return (Path.home() / ".config/blurcam/source").read_text().strip()
        except FileNotFoundError:
            return "off"

    def find_device(self, selected):
        if selected == "off":
            return None
        for name in sorted(Path("/sys/class/video4linux").glob("video*/name")):
            try:
                if name.read_text().strip() != selected:
                    continue
                device = "/dev/" + name.parent.name
                info = subprocess.run(
                    ["udevadm", "info", "--query=property", "--name", device],
                    capture_output=True, text=True, check=True, timeout=2,
                ).stdout
                if "ID_V4L_CAPABILITIES=:capture:" in info:
                    return device
            except (OSError, subprocess.SubprocessError):
                continue
        return None

    def read(self):
        now = time.monotonic()
        if now >= self.next_check:
            self.next_check = now + 1.0
            selected = self.selected_input()
            if selected != self.selection or (selected != "off" and
                    (self.capture is None or not Path(self.device).exists())):
                self.selection = selected
                self.release()
                device = self.find_device(selected)
                if device:
                    capture = original_capture(device, cv2.CAP_V4L2)
                    if capture.isOpened():
                        for key, value in self.properties.items():
                            capture.set(key, value)
                        self.capture = capture
                        self.device = device
                        print(f"BlurCam input: {selected} ({device})", flush=True)
                    else:
                        capture.release()
                elif selected == "off":
                    print("BlurCam input off", flush=True)

        if self.capture is None:
            return False, None
        ok, frame = self.capture.read()
        if not ok:
            self.release()
            return False, None
        width = int(self.properties.get(cv2.CAP_PROP_FRAME_WIDTH, frame.shape[1]))
        height = int(self.properties.get(cv2.CAP_PROP_FRAME_HEIGHT, frame.shape[0]))
        if frame.shape[:2] != (height, width):
            source_height, source_width = frame.shape[:2]
            # Center-crop to match target aspect ratio instead of adding black
            # pillarboxes/letterboxes that background blur would bleed into the frame.
            scale = max(width / source_width, height / source_height)
            scaled_width = max(width, round(source_width * scale))
            scaled_height = max(height, round(source_height * scale))
            resized = cv2.resize(frame, (scaled_width, scaled_height),
                                 interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
            left = (scaled_width - width) // 2
            top = (scaled_height - height) // 2
            frame = resized[top:top + height, left:left + width].copy()
        frame = _denoise_camera_frame(frame)
        return True, frame


class NV12Camera:
    """Keep BlurCam's RGB interface while publishing NV12 to v4l2loopback."""

    def __init__(self, *args, **kwargs):
        self.width = kwargs['width']
        self.height = kwargs['height']
        if kwargs.get('fmt') != pyvirtualcam.PixelFormat.RGB:
            raise ValueError('Expected BlurCam to provide RGB frames')
        kwargs['fmt'] = pyvirtualcam.PixelFormat.NV12
        self.camera = OriginalCamera(*args, **kwargs)
        subprocess.run(['v4l2-ctl', '-d', self.camera.device, '--set-parm', str(kwargs['fps'])],
                       check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def __getattr__(self, name):
        return getattr(self.camera, name)

    def __enter__(self):
        self.camera.__enter__()
        return self

    def __exit__(self, *args):
        return self.camera.__exit__(*args)

    def send(self, rgb):
        self.camera.send(_pack_nv12(rgb, cv2.COLOR_RGB2YUV_I420))


def camera_consumers(device):
    """Find native camera clients and QEMU processes with the loopback open."""
    native_consumer = False
    qemu_readers = []
    own_pid = str(os.getpid())
    for proc in Path("/proc").iterdir():
        if not proc.name.isdecimal() or proc.name == own_pid:
            continue
        try:
            with os.scandir(proc / "fd") as descriptors:
                for descriptor in descriptors:
                    try:
                        target = os.readlink(descriptor.path)
                    except OSError:
                        continue
                    if target == device:
                        if (proc / "comm").read_text().startswith("qemu-system-"):
                            qemu_readers.append(proc)
                        else:
                            native_consumer = True
                        break
        except OSError:
            # The process exited or belongs to a different user.
            continue
    return native_consumer, qemu_readers


def is_qemu_streaming(proc, device):
    # This V4L2 backend opens the device at VM startup. It maps its frame
    # buffers on STREAMON and unmaps them on STREAMOFF.
    try:
        with (proc / "maps").open() as mappings:
            return any(line.rstrip().endswith(" " + device) for line in mappings)
    except OSError:
        return False


def watch_existing_consumers(self):
    """Track process opens and QEMU streaming independently."""
    with INotify() as inotify:
        inotify.add_watch(self.device, flags.OPEN | flags.CLOSE_NOWRITE | flags.CLOSE_WRITE)
        native_consumer, qemu_readers = camera_consumers(self.device)
        while not self.stop_event.is_set():
            has_consumers = native_consumer or any(
                is_qemu_streaming(proc, self.device) for proc in qemu_readers
            )
            if has_consumers != self.has_consumers:
                self.has_consumers = has_consumers
                self.consumer_event.set()
            # Changes in frame mappings do not generate inotify events.
            if inotify.read(timeout=250 if qemu_readers else 500):
                time.sleep(0.05)  # Let procfs catch up with the open/close.
                native_consumer, qemu_readers = camera_consumers(self.device)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--screenferry-nv12"]:
        width, height = map(int, sys.argv[2:])
        raise SystemExit(_screenferry(width, height))

    # Only the standalone physical-camera daemon may select or open devices.
    import pyvirtualcam
    from inotify_simple import INotify, flags
    from linuxcam.daemon import BlurDaemon
    from linuxcam.segmentation import SelfieSegmentation

    _stabilize_segmentation(SelfieSegmentation)
    original_capture = cv2.VideoCapture
    OriginalCamera = pyvirtualcam.Camera
    cv2.VideoCapture = SwitchingCapture
    pyvirtualcam.Camera = NV12Camera
    BlurDaemon._inotify_watcher = watch_existing_consumers
    from linuxcam.cli import main
    raise SystemExit(main())
