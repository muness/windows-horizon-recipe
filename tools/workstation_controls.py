"""Live controls for a session-libvirt Windows workstation."""
import json
from pathlib import Path
import subprocess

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


def vm_pid(domain):
    uuid = run("virsh", "-c", "qemu:///session", "domuuid", domain)
    for path in Path("/proc").glob("[0-9]*"):
        try:
            if not (path / "exe").readlink().name.startswith("qemu-system-"):
                continue
            args = (path / "cmdline").read_bytes().split(b"\0")
            if any(flag == b"-uuid" and value == uuid.encode() for flag, value in zip(args, args[1:])):
                return int(path.name)
        except OSError:
            continue


def routes(domain):
    pid = vm_pid(domain)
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
        streams = json.loads(run("pactl", "-f", "json", "list", kind))
        matches = [s for s in streams if str(s.get("properties", {}).get("client.id")) in clients]
        stream = matches[0] if len(matches) == 1 else None
        current = next((d["name"] for d in devices if stream and d["index"] == stream[endpoint]), None)
        results[role] = (options, run("pactl", "get-default-" + endpoint), stream, current)
    return results


def changes(state, picks):
    moves = []
    for role, (_, endpoint, kind) in ROLES.items():
        devices, default, stream, current = state[role]
        target = picks[role] or default
        if not current or target not in devices:
            raise ValueError(f"{ROLES[role][0]} route unavailable. Check the device and refresh during guest audio.")
        if current != target:
            moves.append(("move-" + kind[:-1], str(stream["index"]), current, target))
    return moves


class Audio:
    def __init__(self, box, domain, saved, edited):
        self.domain, self.saved, self.edited = domain, saved, edited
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
            state = routes(self.domain)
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
            active = devices.get(current, current or "No identifiable VM stream")
            if stream and stream.get("corked"):
                active += " (idle)"
            saved = devices.get(self.saved[role], self.saved[role] or "Host default")
            lines.append(f"{ROLES[role][0]}   Current: {active}\n                  Saved: {saved}")
        self.summary.set_text("\n".join(lines))
        self.state = state
        self.update()

    def update(self):
        ready = False
        if self.state:
            try:
                ready = bool(changes(self.state, self.picks()))
            except ValueError as exc:
                self.note.set_text(str(exc))
            else:
                self.note.set_text("")
        self.apply.set_sensitive(ready)
        self.edited()

    def on_apply(self, *_):
        moved = []
        try:
            for command, index, old, target in changes(routes(self.domain), self.picks()):
                run("pactl", command, index, target)
                moved.append((command, index, old))
        except ERRORS as exc:
            failures = []
            for command, index, old in reversed(moved):
                try:
                    run("pactl", command, index, old)
                except ERRORS as rollback:
                    failures.append(str(rollback))
            message = "Audio update failed. " + str(exc) + " ".join(failures)
        else:
            message = "Applied to the running VM."
        self.refresh()
        if message == "Applied to the running VM.":
            try:
                confirmed = bool(self.state) and not changes(self.state, self.picks())
            except ValueError:
                confirmed = False
            if not confirmed:
                message = "The host accepted the request, but the selected routes could not be verified."
        self.note.set_text(message)


class Display:
    """Use the tray's own presets, persistence and viewer reconnection."""
    def __init__(self, box, domain, helper, bus_name, saved):
        self.domain, self.helper, self.saved = domain, helper, saved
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
        self.apply.set_sensitive(bool(mode and (mode != self.pref or
                                 (self.current and mode != "fit" and mode != self.current))))

    def refresh(self, reset=False):
        self.pref = self.saved.read_text().strip() if self.saved.exists() else ""
        try:
            gpu = gpu_socket(self.domain)
            display = "unix:" + str(gpu) if gpu.is_socket() else run("virsh", "-c", "qemu:///session", "vncdisplay", self.domain)
            self.current = run(self.helper, "--current", display)
        except ERRORS:
            self.current = ""
        self.label.set_text(f"VM resolution: {self.current or 'Unavailable'}    Saved: {self.pref or 'Unset'}")
        if reset:
            self.combo.set_active_id(self.pref or self.current)
        self.sensitivity()
        return False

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
