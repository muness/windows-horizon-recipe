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
available is disabled and its tooltip says what it is waiting for. A check with `notify_lost`
raises a desktop notification when it goes from true to false (workstation_watch.py), and a
button with `output = true` raises one when its command fails.
"""
import subprocess
from threading import Event, Thread

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk
from workstation_steps import argv_of, availability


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
            Thread(target=self.capture, args=(argv, action.get("timeout", 120), button, action["label"]), daemon=True).start()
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

    def capture(self, argv, timeout, button, label):
        try:
            result = subprocess.run(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                                    timeout=timeout)
            text = result.stdout + result.stderr
            failed = bool(result.returncode)
            if failed:
                text += f"\n(exit status {result.returncode})"
        except subprocess.TimeoutExpired:
            text, failed = f"Timed out after {timeout} s.", True
        except OSError as exc:
            text, failed = str(exc), True
        if failed:
            subprocess.Popen(["notify-send", "-u", "critical", "Step failed", label])
        GLib.idle_add(self.finish, button, "$ " + " ".join(argv) + "\n" + text)

    def finish(self, button, text):
        if not self.closed:
            self.show(text)
            self.busy.discard(button)
            self.apply()
            self.wake.set()
        return False
