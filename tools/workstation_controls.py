"""Live controls for a session-libvirt Windows workstation."""
import json
from pathlib import Path
import re
import subprocess
import uuid

import dbus
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk
from display_socket import gpu_socket

ROLES = {"input": ("Microphone", "source", "source-outputs"),
         "output": ("Speakers", "sink", "sink-inputs")}
ERRORS = (OSError, ValueError, subprocess.SubprocessError)


def run(*cmd):
    result = subprocess.run(cmd, text=True, capture_output=True, timeout=4)
    if result.returncode:
        raise ValueError(result.stderr.strip() or f"{cmd[0]} exited with status {result.returncode}")
    return result.stdout.strip()


SIZE = re.compile(r"\d{3,5}x\d{3,5}")


def remember_size(current, boot_size, last_file):
    """Keep the last size the user had running, not the firmware default a boot starts at."""
    if SIZE.fullmatch(current or "") and current != boot_size:
        if not last_file.exists() or last_file.read_text().strip() != current:
            last_file.write_text(current + "\n")


def refit_target(saved_mode, last_file, boot_size):
    """The size to restore after a boot: the saved preset, else the last size the user had.

    None when there is nothing to restore or the VM already boots at that size.
    """
    target = saved_mode if SIZE.fullmatch(saved_mode or "") else (
        last_file.read_text().strip() if last_file.exists() else "")
    return target if SIZE.fullmatch(target) and target != boot_size else None


def vm_pid(domain):
    try:
        uuid_arg = str(uuid.UUID(domain)).encode()
    except ValueError:
        uuid_arg = run("virsh", "--readonly", "-c", "qemu:///session", "domuuid", domain).encode()
    for path in Path("/proc").glob("[0-9]*"):
        try:
            if not (path / "exe").readlink().name.startswith("qemu-system-"):
                continue
            args = (path / "cmdline").read_bytes().split(b"\0")
            if any(flag == b"-uuid" and value == uuid_arg for flag, value in zip(args, args[1:])):
                return int(path.name)
        except OSError:
            continue


def routes(domain, *, live=True):
    pid = vm_pid(domain) if live else None
    clients = set()
    if pid:
        for item in json.loads(run("pw-dump")):
            if item["type"] == "PipeWire:Interface:Client":
                props = item["info"]["props"]
                if str(props.get("pipewire.sec.pid")) == str(pid):
                    clients.add(str(item["id"]))
    results = {}
    for role, (_, endpoint, kind) in ROLES.items():
        devices = json.loads(run("pactl", "-f", "json", "list", endpoint + "s"))
        options = {d["name"]: d["description"] for d in devices if not d["name"].endswith(".monitor")}
        streams = json.loads(run("pactl", "-f", "json", "list", kind)) if clients else []
        matches = [s for s in streams if str(s.get("properties", {}).get("client.id")) in clients]
        stream = matches[0] if len(matches) == 1 else None
        current = next((d["name"] for d in devices if stream and d["index"] == stream[endpoint]), None)
        results[role] = (options, run("pactl", "get-default-" + endpoint), stream, current)
    return results


def changes(state, picks):
    moves = []
    for role, (_, _, kind) in ROLES.items():
        devices, default, stream, current = state[role]
        target = picks[role] or default
        if stream and current and target in devices and current != target:
            moves.append((role, "move-" + kind[:-1], str(stream["index"]), current, target))
    return moves


class Audio:
    def __init__(self, box, domain, saved, edited, vm_state):
        self.domain, self.saved, self.edited, self.vm_state = domain, saved, edited, vm_state
        self.combos, self.state = {}, {}
        self.summary = Gtk.Label(xalign=0, wrap=True, selectable=True)
        box.add(self.summary)
        for role, (label, _, _) in ROLES.items():
            box.add(Gtk.Label(label=label, xalign=0))
            combo = Gtk.ComboBoxText()
            self.combos[role] = combo
            combo.connect("changed", lambda *_: self.update())
            box.add(combo)
        self.apply = Gtk.Button(label="Apply Audio Now")
        self.apply.connect("clicked", self.on_apply)
        box.add(self.apply)
        self.note = Gtk.Label(xalign=0, wrap=True)
        box.add(self.note)
        self.refresh(reset=True)

    def picks(self):
        return {k: combo.get_active_id() or "" for k, combo in self.combos.items()}

    def refresh(self, reset=False):
        picks = self.saved.copy() if reset else self.picks()
        self.state = {}
        try:
            state = routes(self.domain, live=self.vm_state == "running")
            self.note.set_text("")
        except ERRORS as exc:
            self.note.set_text(str(exc))
            state = {}
        lines = []
        for role, combo in self.combos.items():
            devices, _, stream, current = state.get(role, ({}, "", None, None))
            combo.remove_all()
            combo.append("", "Host default")
            for key, label in devices.items():
                combo.append(key, label)
            if picks[role] and picks[role] not in devices:
                combo.append(picks[role], picks[role] + " (unavailable)")
            combo.set_active_id(picks[role])
            if self.vm_state == "shut off":
                active = "VM is off"
            elif self.vm_state != "running":
                active = "No live route · " + self.vm_state
            elif not state:
                active = "Could not read host audio"
            elif not stream:
                active = "No identifiable Windows capture stream" if role == "input" else "No identifiable Windows playback stream"
            else:
                active = devices.get(current, current or "Stream has no host route")
            if stream and stream.get("corked"):
                active += " (idle)"
            saved = devices.get(self.saved[role], self.saved[role] or "Host default")
            lines.append(f"{ROLES[role][0]}   Current: {active}\n                  Saved: {saved}")
        self.summary.set_text("\n".join(lines))
        self.state = state
        self.update()

    def update(self):
        picks = self.picks()
        if self.state:
            if self.vm_state == "shut off":
                note = "Windows is off. You can still save device choices for the next start."
            elif self.vm_state != "running":
                note = "Live audio routing requires a running VM."
            else:
                notes = []
                for role, (devices, default, stream, current) in self.state.items():
                    if (picks[role] or default) not in devices:
                        notes.append(f"{ROLES[role][0]}: selected host device is not available.")
                    elif not stream or not current:
                        action = "microphone capture" if role == "input" else "sound playback"
                        notes.append(f"For a live {ROLES[role][0].lower()} route, start {action} in Windows and refresh.")
                note = "\n".join(notes)
            self.note.set_text(note)
        self.apply.set_sensitive(bool(self.state and changes(self.state, picks)))
        self.edited()

    def on_apply(self, *_):
        moved = []
        try:
            for role, command, index, old, target in changes(routes(self.domain), self.picks()):
                run("pactl", command, index, target)
                moved.append((role, command, index, old, target))
        except ERRORS as exc:
            failures = []
            for _, command, index, old, _ in reversed(moved):
                try:
                    run("pactl", command, index, old)
                except ERRORS as rollback:
                    failures.append(str(rollback))
            message = "Audio update failed. " + str(exc) + " ".join(failures)
        else:
            message = ""
        self.refresh()
        if moved and not message:
            if all(role in self.state and self.state[role][3] == target for role, _, _, _, target in moved):
                message = "Applied to Windows: " + ", ".join(ROLES[m[0]][0].lower() for m in moved) + "."
            else:
                message = "The host accepted the move, but the new route could not be verified."
        if message:
            self.note.set_text(message)


class Display:
    """Use the tray's own presets, persistence and viewer reconnection."""
    def __init__(self, box, domain, helper, bus_name, saved, boot_size=""):
        self.domain, self.helper, self.saved = domain, helper, saved
        self.boot_size, self.last_file = boot_size, saved.parent / "last-resolution"
        self.refit_tries, self.refit_process = 0, None
        self.vm_state = "checking VM state"
        self.label = Gtk.Label(xalign=0)
        self.combo = Gtk.ComboBoxText()
        self.apply = Gtk.Button(label="Apply Display Mode")
        for widget in (self.label, self.combo, self.apply):
            box.add(widget)
        self.modes = {}
        try:
            self.menu = dbus.Interface(dbus.SessionBus().get_object(bus_name, "/Menu"), "com.canonical.dbusmenu")
            _, layout = self.menu.GetLayout(4, 1, ["label"])
            for index, props, _ in layout[2]:
                label = str(props["label"])
                mode = label.split()[0].replace("×", "x") if "×" in label else "fit"
                self.modes[mode] = index
                self.combo.append(mode, label)
        except dbus.DBusException:
            self.apply.set_tooltip_text("Open the workstation tray to change display mode.")
        self.combo.connect("changed", lambda *_: self.sensitivity())
        self.apply.connect("clicked", self.activate)
        self.refresh(reset=True)

    def sensitivity(self):
        mode = self.combo.get_active_id()
        self.apply.set_sensitive(bool(self.vm_state == "running" and mode and (mode != self.pref or
                                 (self.current and mode != "fit" and mode != self.current))))

    def refresh(self, reset=False):
        self.pref = self.saved.read_text().strip() if self.saved.exists() else ""
        self.current = ""
        if self.vm_state == "running":
            try:
                self.current = run(self.helper, "--current", self.endpoint())
                remember_size(self.current, self.boot_size, self.last_file)
            except ERRORS:
                pass
        inactive = "VM is off" if self.vm_state == "shut off" else self.vm_state
        value = self.current or ("Unavailable" if self.vm_state == "running" else inactive)
        self.label.set_text(f"VM resolution: {value}    Saved: {self.pref or 'Unset'}")
        if reset:
            self.combo.set_active_id(self.pref or self.current)
        self.sensitivity()
        return False

    def endpoint(self):
        gpu = gpu_socket(self.domain)
        return "unix:" + str(gpu) if gpu.is_socket() else run("virsh", "--readonly", "-c", "qemu:///session", "vncdisplay", self.domain)

    def remember(self):
        """Last chance to read the running size, as the VM leaves 'running'."""
        try:
            remember_size(run(self.helper, "--current", self.endpoint()), self.boot_size, self.last_file)
        except ERRORS:
            pass

    def after_boot(self):
        """Windows comes up at the firmware's size. Put it back to the saved or last-used one."""
        self.refit_tries = 0
        GLib.timeout_add_seconds(8, self.refit)

    def refit(self):
        self.refit_tries += 1
        if self.vm_state != "running" or self.refit_tries > 30:
            return False
        target = refit_target(self.pref, self.last_file, self.boot_size)
        if not target:
            return False
        try:
            current = run(self.helper, "--current", self.endpoint())
        except ERRORS:
            current = ""
        if current == target:
            self.refresh()
            return False
        # The resize service may not be running yet; keep trying until it takes.
        if current and (self.refit_process is None or self.refit_process.poll() is not None):
            try:
                self.refit_process = subprocess.Popen([str(self.helper), target, self.endpoint()],
                                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except ERRORS:
                return False
        return True

    def activate(self, *_):
        mode = self.combo.get_active_id()
        try:
            self.menu.Event(self.modes[mode], "clicked", dbus.String(""), dbus.UInt32(0))
        except dbus.DBusException as exc:
            self.label.set_text(str(exc))
            return
        self.refresh()
        for seconds in (2, 6, 12):
            GLib.timeout_add_seconds(seconds, self.refresh)
