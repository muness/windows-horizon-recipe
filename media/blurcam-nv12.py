#!/usr/bin/env python3
"""Run BlurCam with an NV12 output compatible with the VM's USB camera."""
import os
from pathlib import Path

import cv2
import numpy as np
import pyvirtualcam
import subprocess
import time
from inotify_simple import INotify, flags
from linuxcam.daemon import BlurDaemon

OriginalCamera = pyvirtualcam.Camera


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
            scale = min(width / source_width, height / source_height)
            scaled_width = max(1, round(source_width * scale))
            scaled_height = max(1, round(source_height * scale))
            resized = cv2.resize(frame, (scaled_width, scaled_height),
                                 interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
            frame = np.zeros((height, width, 3), dtype=resized.dtype)
            left = (width - scaled_width) // 2
            top = (height - scaled_height) // 2
            frame[top:top + scaled_height, left:left + scaled_width] = resized
        return True, frame


original_capture = cv2.VideoCapture

# This process runs only the BlurCam worker.
cv2.VideoCapture = SwitchingCapture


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
        width, height = self.width, self.height
        planar = cv2.cvtColor(rgb, cv2.COLOR_RGB2YUV_I420).reshape(-1)
        pixels = width * height
        quarter = pixels // 4
        output = np.empty(pixels + 2 * quarter, dtype=np.uint8)
        output[:pixels] = planar[:pixels]
        output[pixels::2] = planar[pixels:pixels + quarter]
        output[pixels + 1::2] = planar[pixels + quarter:pixels + 2 * quarter]
        self.camera.send(output)


pyvirtualcam.Camera = NV12Camera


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


BlurDaemon._inotify_watcher = watch_existing_consumers
from linuxcam.cli import main
raise SystemExit(main())
