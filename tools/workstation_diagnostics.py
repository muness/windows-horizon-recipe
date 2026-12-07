"""Passive workstation snapshot: configuration is not evidence of a live connection."""
import os
from pathlib import Path
import re
import subprocess
from threading import Thread
import uuid
import xml.etree.ElementTree as ET

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk
from workstation_controls import routes, vm_pid

Q = "{http://libvirt.org/schemas/domain/qemu/1.0}"
ERRORS = (OSError, ValueError, subprocess.SubprocessError)


def query(*args):
    return subprocess.check_output(args, stderr=subprocess.DEVNULL, text=True, timeout=3,
                                   env={**os.environ, "LC_ALL": "C", "LIBVIRT_AUTOSTART": "0"}).strip()


def virsh(*args):
    return query("virsh", "--readonly", "-q", "-c", "qemu:///session", *args)


def definition(target, expected, domain, *, inactive=False):
    root = ET.fromstring(virsh("dumpxml", target, *(["--inactive"] if inactive else [])))
    if root.findtext("uuid") != expected or root.findtext("name") != domain:
        raise ValueError("VM identity mismatch")
    return root


def arguments(root):
    values = [a.get("value", "") for a in root.findall(f"./{Q}commandline/{Q}arg")]
    for flag, value in zip(values, values[1:]):
        if flag not in {"-audiodev", "-chardev", "-device", "-videodev", "-vnc"}:
            continue
        fields = [f.replace("\0", ",") for f in value.replace(",,", "\0").split(",")]
        yield flag, fields[0], dict(f.split("=", 1) for f in fields[1:] if "=" in f)


def camera(args):
    """Follow the frontend to its backend; a dangling -videodev is not a guest camera."""
    for flag, kind, opts in args:
        if flag != "-device":
            continue
        if kind == "usb-video":
            backend, key, ref, path = "-videodev", "v4l2", "videodev", "device"
        elif kind == "vhost-user-media-pci":
            backend, key, ref, path = "-chardev", "socket", "chardev", "path"
        else:
            continue
        target = next((o.get(path) for f, k, o in args if f == backend and k == key
                       and o.get("id") and o["id"] == opts.get(ref)), None)
        return kind, target
    return None, None


def video_names():
    names = {}
    for p in Path("/sys/class/video4linux").glob("video*/name"):
        try:
            names["/dev/" + p.parent.name] = p.read_text().strip()
        except OSError:  # Device unplugged during snapshot.
            continue
    return names


def fd_targets(pid):
    """Read symlink metadata only. Never open a device, input event, or framebuffer."""
    targets = set()
    for fd in (Path("/proc") / str(pid) / "fd").iterdir():
        try:
            targets.add(os.readlink(fd))
        except FileNotFoundError:  # Closed since readdir.
            continue
    return targets


def observed_source(targets, names):
    if targets is None:
        return "source not observable"
    devices = sorted(p for p in targets if re.fullmatch(r"/dev/video\d+(?: \(deleted\))?", p)
                     and names.get(p) != "BlurCam")
    return ", ".join(f"{names.get(p, 'Unidentified camera')} ({p})" for p in devices) or "no physical camera open"


def blurcam(names):
    try:
        selected = (Path.home() / ".config/blurcam/source").read_text().strip() or "off"
    except FileNotFoundError:
        selected = "off"  # Same default as SwitchingCapture.
    except OSError:
        selected = "unavailable"
    if selected not in ("off", "unavailable") and selected not in names.values():
        selected += " (device not found)"
    try:
        pid = int(query("systemctl", "--user", "show", "horizon-blurcam.service", "-p", "MainPID", "--value"))
        actual = observed_source(fd_targets(pid), names) if pid else "worker not running"
    except ERRORS:
        actual = "worker/source not observable"
    return f"{actual} · selected: {selected}"


def camera_text(spec, names, targets=None, *, live=False):
    kind, path = spec
    if not kind:
        return "not attached" if live else "off"
    if not path:
        return f"{kind} (backend not identified)"
    node = Path(path)
    if kind == "usb-video":
        resolved = str(node.resolve())
        desc = f"{names.get(resolved, 'V4L2 camera')} ({path})"
        if not node.exists():
            return desc + " · device missing"
        if live:
            if targets is None:
                return desc + " · QEMU open not observable"
            return desc + (" · open by QEMU" if resolved in targets else " · not open by QEMU")
        return desc
    return f"VirtIO media ({path})" + ("" if node.is_socket() else " · socket missing")


def virtio_source(path, names):
    # The recipe's socket-activated backend may spawn a producer. Attribute only
    # file descriptors in the service cgroup associated with this exact socket.
    try:
        listing = query("systemctl", "--user", "list-sockets", "--no-legend", "--no-pager", "--plain")
        entries = (line.strip().rsplit(None, 2) for line in listing.splitlines())
        service = next((cols[2] for cols in entries if len(cols) == 3 and cols[0] == path), None)
        if not service or not service.endswith(".service"):
            return "backend source not observable"
        group = query("systemctl", "--user", "show", service, "-p", "ControlGroup", "--value")
        if not group.startswith("/") or group == "/":
            return "backend not active"
        pids = (Path("/sys/fs/cgroup") / group.lstrip("/") / "cgroup.procs").read_text().split()
        return observed_source(set().union(*(fd_targets(int(pid)) for pid in pids)), names)
    except ERRORS:
        return "backend source not observable"


def host_keyboard():
    names = set()
    unknown = False
    for event in Path("/sys/class/input").glob("event*"):
        if "/devices/virtual/" in str(event.resolve()):
            continue
        try:
            dev = (event / "dev").read_text().strip()
            props = (Path("/run/udev/data") / ("c" + dev)).read_text().splitlines()
            if "E:ID_INPUT_KEYBOARD=1" in props:
                names.add((event / "device/name").read_text().strip())
        except OSError:
            unknown = True
    if not names:
        return "not observable" if unknown else "no physical keyboard identified by udev"
    return ", ".join(sorted(names)[:2]) + (f" (+{len(names) - 2} more)" if len(names) > 2 else "")


def guest_inputs(root, args):
    devices = []
    for item in root.findall("devices/input"):
        desc = f"{item.get('bus', 'virtual').upper()} {item.get('type', 'input')}"
        addr = item.find("address")
        if addr is not None and addr.get("port"):
            desc += " (port " + addr.get("port") + ")"
        devices.append(desc)
    for flag, kind, opts in args:
        if flag == "-device" and kind in {"usb-kbd", "usb-mouse", "usb-tablet", "virtio-keyboard-pci"}:
            devices.append(kind + (" (port " + opts["port"] + ")" if "port" in opts else ""))
    return ", ".join(devices) or "none identified"


def display(root, args):
    cards = [n.get("device") or n.get("type", "unknown") for n in root.findall("devices/video/model")]
    graphics = [n.get("type", "unknown").upper() for n in root.findall("devices/graphics")]
    if any(flag == "-vnc" for flag, _, _ in args) and "VNC" not in graphics:
        graphics.append("VNC")
    return f"{', '.join(cards) or 'no video model'} · {', '.join(graphics) or 'no display transport'}"


def viewer_links(root, args, pid, targets):
    # Count established server-side sockets owned by this exact QEMU instance,
    # not viewer processes/windows. Don't connect a test viewer or send input.
    ports, paths = set(), set()
    for graphics in root.findall("devices/graphics[@type='vnc']"):
        if graphics.get("port", "").isdigit() and int(graphics.get("port")) > 0:
            ports.add(int(graphics.get("port")))
        for path in [graphics.get("socket"), *(n.get("socket") for n in graphics.findall("listen"))]:
            if path:
                paths.add(path)
    paths.update(kind[5:] for flag, kind, _ in args if flag == "-vnc" and kind.startswith("unix:"))
    if not (ports or paths) or targets is None:
        return "viewer connection not observable"
    inodes = {t[8:-1] for t in targets if t.startswith("socket:[") and t.endswith("]")}
    net = Path("/proc") / str(pid) / "net"
    count = 0
    try:
        if paths:
            for line in (net / "unix").read_text().splitlines()[1:]:
                f = line.split(None, 7)
                if len(f) == 8 and f[4:6] == ["0001", "03"] and f[6] in inodes and f[7] in paths:
                    count += 1
        if ports:
            for table in ("tcp", "tcp6"):
                if table == "tcp6" and not (net / table).exists():
                    continue
                for line in (net / table).read_text().splitlines()[1:]:
                    f = line.split()
                    if f[3] == "01" and f[9] in inodes and int(f[1].split(":")[1], 16) in ports:
                        count += 1
    except (OSError, ValueError, IndexError):
        return "viewer connection not observable"
    return f"{count} VNC connection{'s' if count != 1 else ''} (not evidence of typing)"


def scheduling(pid):
    if not pid:
        return "QEMU threads not observable"
    try:
        states = set()
        for task in (Path("/proc") / str(pid) / "task").iterdir():
            try:
                if not (task / "comm").read_text().strip().startswith("data-loop"):
                    continue
                policy = os.sched_getscheduler(int(task.name)) & ~os.SCHED_RESET_ON_FORK
                name = {os.SCHED_FIFO: "FIFO", os.SCHED_RR: "RR"}.get(policy)
                states.add(f"{name} {os.sched_getparam(int(task.name)).sched_priority}" if name else "not RR/FIFO")
            except (FileNotFoundError, ProcessLookupError):
                continue
        return ", ".join(sorted(states)) or "no PipeWire data-loop thread observed"
    except OSError:
        return "thread scheduling not observable"


def audio_status(identity, status, saved):
    audio = next((o for f, k, o in saved if f == "-audiodev" and k == "pipewire" and o.get("id") == "winaudio"), None)
    try:
        # Connecting to a dormant PipeWire/Pulse socket could activate it.
        states = query("systemctl", "--user", "show", "-p", "ActiveState", "--value",
                       "pipewire.service", "pipewire-pulse.service").split()
        state = routes(identity, live=status in ("running", "active")) if states == ["active", "active"] else {}
        unavailable = "audio server unavailable"
    except ERRORS:
        state = {}
        unavailable = "routing not observable"
    rows = []
    for role, label, field in (("input", "Microphone", "in.name"), ("output", "Speakers", "out.name")):
        devices, default, stream, current = state.get(role, ({}, "", None, None))
        choice = audio.get(field) if audio is not None else None
        saved_label = "no workstation audio backend" if audio is None else devices.get(choice, choice or "host default")
        if choice and role in state and choice not in devices:
            saved_label += " (device not listed)"
        if status not in ("running", "active"):
            actual = "VM " + status
        elif role not in state:
            actual = unavailable
        elif stream is None:
            actual = "no uniquely identified VM stream"
        else:
            actual = devices.get(current, current or "route not identified")
        host = devices.get(default, default or "none") if role in state else "unavailable"
        rows.append(f"{label}: {actual}\n   Saved: {saved_label} · host default: {host}")
        others = sorted({description for name, description in devices.items() if name != default})
        if others:
            rows[-1] += " · also available: " + ", ".join(others[:2])
            if len(others) > 2:
                rows[-1] += f" (+{len(others) - 2} more)"
    return rows


def snapshot(cfg):
    domain = cfg["domain"]
    names = video_names()
    host = ["Host keyboard: " + host_keyboard(), "Host BlurCam (loopback): " + blurcam(names)]
    try:
        identity = str(uuid.UUID((Path(cfg["directory"]).expanduser() / "domain.uuid").read_text().strip()))
        current = definition(domain, identity, domain)
        live = current.get("id", "").isdigit()
        saved = definition(identity, identity, domain, inactive=True) if live else current
    except (ET.ParseError, *ERRORS) as exc:
        problem = "identity mismatch" if str(exc) == "VM identity mismatch" else "VM definition or identity unavailable"
        return "\n".join([f"{domain}: {problem}; guest diagnostics not collected.", *host])

    args = list(arguments(current))
    saved_args = list(arguments(saved)) if live else args
    status = "active" if live else "stopped"
    pid = targets = None
    if live:
        try:
            status = virsh("domstate", identity) or status
            pid = vm_pid(identity)
            if pid:
                targets = fd_targets(pid)
        except ERRORS:
            pass
    audio = audio_status(identity, status, saved_args)
    spec = camera(args)
    attached = camera_text(spec, names, targets, live=True) if live else "VM stopped (not attached)"
    if live and spec[0] == "vhost-user-media-pci" and spec[1]:
        attached += " · " + virtio_source(spec[1], names)
    try:
        rtkit = query("systemctl", "show", "rtkit-daemon.service", "-p", "ActiveState", "--value")
    except ERRORS:
        rtkit = "not observable"
    rows = [f"{domain}: {status}", *audio, "Guest camera: " + attached,
            "   Saved: " + camera_text(camera(saved_args), names), *host,
            ("Guest input: " if live else "Guest input (saved): ") + guest_inputs(current, args),
            ("Display: " if live else "Display (saved): ") + display(current, args),
            "Viewer: " + (viewer_links(current, args, pid, targets) if live else "VM stopped"),
            f"RTKit service: {rtkit} · QEMU PipeWire data-loop: " + (scheduling(pid) if live else "VM stopped")]
    if live:
        try:
            if virsh("domid", identity) != current.get("id"):
                return f"{domain}: VM changed during refresh; refresh again."
        except ERRORS:
            return f"{domain}: VM no longer observable; refresh again."
    return "\n".join(rows)


class Diagnostics:
    def __init__(self, box, profile: Path, cfg: dict):
        self.cfg = cfg
        self.busy = self.pending = self.closed = False
        self.view = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                                 left_margin=5, right_margin=5, pixels_below_lines=2)
        self.view.set_tooltip_text(str(profile))
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(265)
        scroll.add(self.view)
        box.pack_start(scroll, True, True, 0)
        box.connect("destroy", self._destroy)

    def _destroy(self, *_):
        self.closed = True

    def refresh(self):
        if self.closed:
            return
        if self.busy:
            self.pending = True
            return
        self.busy = True
        self.view.get_buffer().set_text("Checking workstation…")
        Thread(target=self._collect, daemon=True).start()

    def _collect(self):
        try:
            text = snapshot(self.cfg)
        except (ET.ParseError, *ERRORS):
            text = "Diagnostics unavailable. Refresh to try again."
        GLib.idle_add(self._finish, text)

    def _finish(self, text):
        self.busy = False
        if self.closed:
            return False
        if self.pending:
            self.pending = False
            self.refresh()
        else:
            self.view.get_buffer().set_text(text)
        return False
