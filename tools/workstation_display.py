"""Display tab: set the guest's screen size when asked. Nothing here resizes on its own."""
import json
from pathlib import Path
import re
import subprocess

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk
from display_socket import gpu_socket
from workstation_controls import ERRORS, run
from workstation_power import in_background

TOOLS = Path(__file__).resolve().parent


def parse(text):
    """The size that starts an entry such as '3840x1600 · DP-3', if the guest can take it."""
    match = re.match(r"\s*(\d+)\s*[x×]\s*(\d+)", text or "")
    # The limits are fit-vnc-window's.
    if match and 640 <= int(match[1]) <= 8192 and 480 <= int(match[2]) <= 8192:
        return f"{int(match[1])}x{int(match[2])}"
    return None


def size_of(monitor):
    return f'{monitor["width"]}x{monitor["height"]}'


def current_monitor(monitors, clients, title):
    """The monitor showing the VM's viewer; with no viewer open, the focused one. None if neither."""
    viewer = next((c.get("monitor") for c in clients
                   if c.get("class") == "org.remmina.Remmina" and c.get("title") == title), None)
    return (next((m for m in monitors if m["id"] == viewer), None)
            or next((m for m in monitors if m.get("focused")), None))


def monitor_choices(monitors, current):
    """{size: label} with each host monitor's pixel size, the current monitor first."""
    choices = {}
    for monitor in sorted(monitors, key=lambda m: m is not current):
        label = monitor["name"] + (" (current)" if monitor is current else "")
        choices[size_of(monitor)] = f"{choices[size_of(monitor)]}, {label}" if size_of(monitor) in choices else label
    return choices


def boot_resolution(root):
    """The <resolution> of the resizable VirtIO display in a definition, or None."""
    for video in root.findall("devices/video"):
        alias = video.find("alias")
        if alias is not None and alias.get("name") == "ua-dynamic-gpu":
            return video.find("model/resolution")
    return None


class Display:
    def __init__(self, box, cfg, domain, definition, define, remember):
        self.cfg, self.domain = cfg, domain
        self.definition, self.define, self.remember = definition, define, remember
        self.state, self.current, self.boot, self.busy = "checking VM state", None, None, False
        self.monitor = None
        self.summary = Gtk.Label(xalign=0, selectable=True)
        box.add(self.summary)
        box.add(Gtk.Label(label="Size in pixels · pick a monitor or type WIDTHxHEIGHT", xalign=0))
        self.combo = Gtk.ComboBoxText.new_with_entry()
        self.combo.connect("changed", lambda *_: self.update())
        box.add(self.combo)
        self.fill = Gtk.Button(tooltip_text="The monitor showing this VM's viewer, or the focused monitor "
                                            "if no viewer is open.")
        self.fill.connect("clicked", lambda *_: self.combo.get_child().set_text(self.monitor or ""))
        # Shown only where the host can name its monitors (Hyprland).
        self.fill.set_no_show_all(True)
        box.add(self.fill)
        self.apply = Gtk.Button(label="Apply Display Size Now")
        self.apply.connect("clicked", self.on_apply)
        box.add(self.apply)
        self.keep = Gtk.Button(label="Save display size for next start")
        self.keep.connect("clicked", self.on_keep)
        # Only the second, resizable display has a start size in the saved definition.
        if cfg.get("secondary_display"):
            box.add(self.keep)
        self.note = Gtk.Label(xalign=0, wrap=True)
        box.add(self.note)

    def endpoint(self):
        if self.cfg.get("secondary_display"):
            return "unix:" + str(gpu_socket(self.domain))
        return run("virsh", "-c", "qemu:///session", "vncdisplay", self.domain)

    def picked(self):
        return parse(self.combo.get_child().get_text())

    def refresh(self, state):
        """Read the live size, the start size and the host's monitors. Runs when the tab is shown."""
        self.state, self.current, self.boot = state, None, None
        try:
            if state == "running":
                self.current = run(str(TOOLS / "fit-vnc-window"), "--current", self.endpoint())
        except ERRORS:
            pass
        try:
            resolution = boot_resolution(self.definition())
            if resolution is not None:
                self.boot = f'{resolution.get("x")}x{resolution.get("y")}'
        except ERRORS:
            pass
        try:
            monitors = json.loads(run("hyprctl", "monitors", "-j"))
            current = current_monitor(monitors, json.loads(run("hyprctl", "clients", "-j")), self.domain)
        except ERRORS:
            monitors, current = [], None  # Not Hyprland: the size can still be typed.
        self.monitor = current and size_of(current)
        self.fill.set_visible(bool(current))
        if current:
            self.fill.set_label(f'Use Current Monitor · {self.monitor} · {current["name"]}')
        entry = self.combo.get_child()
        text = entry.get_text()
        self.combo.remove_all()
        for size, label in monitor_choices(monitors, current).items():
            self.combo.append_text(f"{size} · {label}")
        # First showing: the current monitor's size, ready to apply.
        entry.set_text(text or self.monitor or self.current or "")
        self.update()

    def update(self):
        size = self.picked()
        if self.current:
            lines = ["Current: " + self.current]
        elif self.state == "shut off":
            lines = ["Current: VM is off"]
        else:
            lines = ["Current: not readable · " + self.state]
        if self.cfg.get("secondary_display"):
            lines.append("At start: " + (self.boot or "not readable"))
        self.summary.set_text("\n".join(lines))
        self.apply.set_sensitive(bool(size and self.current and size != self.current and not self.busy))
        self.keep.set_sensitive(bool(size and self.boot and size != self.boot))

    def on_apply(self, *_):
        size = self.picked()
        try:
            command = [TOOLS / "fit-vnc-window", size, self.endpoint()]
        except ERRORS as exc:
            self.note.set_text(str(exc))
            return
        self.busy = True
        self.update()
        self.note.set_text(f"Asking Windows for {size}…")

        def done(_, error):
            self.busy = False
            self.refresh(self.state)
            if self.current == size:
                self.note.set_text(f"Windows is now at {size}.")
            else:
                self.note.set_text(error or f"Windows did not change to {size}.")
        # fit-vnc-window waits for Windows to switch, which takes seconds.
        in_background(lambda: subprocess.run(command, timeout=30), done)

    def on_keep(self, *_):
        size = self.picked()
        try:
            root = self.definition()
            resolution = boot_resolution(root)
            if resolution is None:
                raise ValueError("The saved definition has no resizable VirtIO display")
            resolution.set("x", size.split("x")[0])
            resolution.set("y", size.split("x")[1])
            self.define(root)
            self.remember({"display": size})
        except ERRORS as exc:
            self.note.set_text(str(exc))
            return
        self.boot = size
        self.update()
        self.note.set_text(f"Saved: Windows starts at {size} from the next VM start.")
