"""One tab per `[[vpn]]` entry in the profile that has `[[vpn.actions]]`: a VPN client window,
status checks, any host-side tool.

The tab is titled "<name> VPN". Each action has a `label` and a `command` (an argument list,
never a shell string). `{wayland_display}`, `{domain}`, `{profile}`, `{uuid}` and `{tools}` are
replaced in the arguments. By default the command starts detached in its own user scope, like
the tray's launchers. With `output = true` it runs to completion (default limit 120 s, `timeout`
changes it) and its output is shown below the buttons.

The steps form a state machine driven by live state, never by what was clicked. `[[vpn.checks]]`
entries (`name`, `label`, `command`) are unprivileged argument lists polled every few seconds;
exit status 0 means true. An action may list `requires` (all must be true), `blocked_by` (none
may be true) and `done` (a check whose truth marks the step complete). A button that isn't
available is disabled and its tooltip says what it is waiting for.
"""
import os
import subprocess
import sys
from pathlib import Path
from threading import Event, Thread

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk


def vpn_tabs(cfg):
    """(title, actions, checks) for each VPN that defines actions."""
    tabs = []
    for vpn in cfg.get("vpn", []):
        if not (isinstance(vpn.get("name"), str) and vpn["name"].strip()):
            raise ValueError("Each [[vpn]] entry in the profile needs a name")
        if vpn.get("actions"):
            checks = vpn.get("checks", [])
            names = [check.get("name") for check in checks]
            for check in checks:
                argv_of(check, "")
                if not isinstance(check.get("name"), str) or names.count(check["name"]) != 1:
                    raise ValueError("Each [[vpn.checks]] entry needs a unique name")
            for action in vpn["actions"]:
                for key in ("requires", "blocked_by"):
                    if not set(action.get(key, [])) <= set(names):
                        raise ValueError(f"{key} of '{action.get('label')}' names an unknown check")
                if "done" in action and action["done"] not in names:
                    raise ValueError(f"done of '{action.get('label')}' names an unknown check")
            tabs.append((vpn["name"].strip() + " VPN", vpn["actions"], checks))
    return tabs


def availability(action, states, labels):
    """(enabled, why not). `states` maps check name to True, False or None (not known yet)."""
    waiting = [labels[n] for n in action.get("requires", []) if not states.get(n)]
    if waiting:
        return False, "Waiting for: " + ", ".join(waiting)
    blocking = [labels[n] for n in action.get("blocked_by", []) if states.get(n)]
    if blocking:
        return False, "Not needed now: " + ", ".join(blocking)
    return True, ""


def argv_of(action, domain, context=None):
    command = action.get("command")
    if not (isinstance(action.get("label"), str) and isinstance(command, list) and command and
            all(isinstance(arg, str) for arg in command)):
        raise ValueError("Each action needs a label and a command list")
    values = {"{wayland_display}": os.environ.get("WAYLAND_DISPLAY", ""), "{domain}": domain,
              "{tools}": str(Path(__file__).resolve().parent), "{python}": sys.executable,
              **(context or {})}
    argv = []
    for arg in command:
        for key, value in values.items():
            arg = arg.replace(key, value)
        argv.append(arg)
    return argv


class Actions:
    def __init__(self, box, domain, actions, report, checks=(), context=None):
        self.domain = domain
        self.report = report
        self.context = context or {}
        self.checks = list(checks)
        self.labels = {c["name"]: c.get("label", c["name"]) for c in self.checks}
        self.states = {}
        self.busy = set()
        self.buttons = []
        self.closed = False
        self.wake = Event()
        self.summary = Gtk.Label(xalign=0, wrap=True)
        if self.checks:
            box.add(self.summary)
        for action in actions:
            button = Gtk.Button(label=str(action.get("label", "?")))
            button.connect("clicked", self.click, action, button)
            box.add(button)
            self.buttons.append((action, button))
        self.view = Gtk.TextView(editable=False, cursor_visible=False, monospace=True,
                                 wrap_mode=Gtk.WrapMode.WORD_CHAR, left_margin=5, right_margin=5)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(220)
        scroll.add(self.view)
        box.pack_start(scroll, True, True, 0)
        box.connect("destroy", self.destroyed)
        self.apply()
        if self.checks:
            Thread(target=self.poll, daemon=True).start()

    def destroyed(self, *_):
        self.closed = True
        self.wake.set()

    def poll(self):
        while not self.closed:
            states = {}
            for check in self.checks:
                try:
                    argv = argv_of(check, self.domain, self.context)
                    states[check["name"]] = subprocess.run(
                        argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=8).returncode == 0
                except (OSError, subprocess.TimeoutExpired, ValueError):
                    states[check["name"]] = False
            GLib.idle_add(self.update, states)
            self.wake.wait(3)
            self.wake.clear()

    def update(self, states):
        if not self.closed:
            self.states = states
            self.apply()
        return False

    def apply(self):
        for action, button in self.buttons:
            enabled, why = availability(action, self.states, self.labels)
            done = self.states.get(action.get("done"))
            label = str(action.get("label", "?"))
            button.set_label(("✓ " if done else "") + label)
            button.set_sensitive(enabled and button not in self.busy)
            button.set_tooltip_text(why or None)
        if self.checks:
            self.summary.set_text("   ".join(
                ("✓ " if self.states.get(c["name"]) else "✗ ") + self.labels[c["name"]] for c in self.checks))

    def show(self, text):
        self.view.get_buffer().set_text(text)

    def click(self, _, action, button):
        try:
            argv = argv_of(action, self.domain, self.context)
        except ValueError as exc:
            self.report(str(exc))
            return
        if action.get("output"):
            self.busy.add(button)
            button.set_sensitive(False)
            self.show("$ " + " ".join(argv) + "\n…")
            Thread(target=self.capture, args=(argv, action.get("timeout", 120), button), daemon=True).start()
            return
        try:
            subprocess.Popen(["systemd-run", "--user", "--scope", "--collect", "--quiet", "--", *argv],
                             stdin=subprocess.DEVNULL)
        except OSError as exc:
            self.report(str(exc))
            return
        self.report("Started " + action["label"] + ".")
        GLib.timeout_add_seconds(2, self.refresh)

    def refresh(self):
        self.wake.set()
        return False

    def capture(self, argv, timeout, button):
        try:
            result = subprocess.run(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                                    timeout=timeout)
            text = result.stdout + result.stderr
            if result.returncode:
                text += f"\n(exit status {result.returncode})"
        except subprocess.TimeoutExpired:
            text = f"Timed out after {timeout} s."
        except OSError as exc:
            text = str(exc)
        GLib.idle_add(self.finish, button, "$ " + " ".join(argv) + "\n" + text)

    def finish(self, button, text):
        if not self.closed:
            self.show(text)
            self.busy.discard(button)
            self.apply()
            self.wake.set()
        return False
