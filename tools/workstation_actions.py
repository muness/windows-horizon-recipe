"""One tab per `[[vpn]]` entry in the profile that has `[[vpn.actions]]`: a VPN client window,
status checks, any host-side tool.

The tab is titled "<name> VPN". Each action has a `label` and a `command` (an argument list,
never a shell string). `{wayland_display}` and `{domain}` are replaced in the arguments. By
default the command starts detached in its own user scope, like the tray's launchers. With
`output = true` it runs to completion (default limit 120 s, `timeout` changes it) and its output
is shown below the buttons.
"""
import os
import subprocess
from threading import Thread

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk


def vpn_tabs(cfg):
    """(title, actions) for each VPN that defines actions."""
    tabs = []
    for vpn in cfg.get("vpn", []):
        if not (isinstance(vpn.get("name"), str) and vpn["name"].strip()):
            raise ValueError("Each [[vpn]] entry in the profile needs a name")
        if vpn.get("actions"):
            tabs.append((vpn["name"].strip() + " VPN", vpn["actions"]))
    return tabs


def argv_of(action, domain):
    command = action.get("command")
    if not (isinstance(action.get("label"), str) and isinstance(command, list) and command and
            all(isinstance(arg, str) for arg in command)):
        raise ValueError("Each action needs a label and a command list")
    values = {"{wayland_display}": os.environ.get("WAYLAND_DISPLAY", ""), "{domain}": domain}
    argv = []
    for arg in command:
        for key, value in values.items():
            arg = arg.replace(key, value)
        argv.append(arg)
    return argv


class Actions:
    def __init__(self, box, domain, actions, report):
        self.domain = domain
        self.report = report
        self.closed = False
        for action in actions:
            button = Gtk.Button(label=str(action.get("label", "?")))
            button.connect("clicked", self.click, action, button)
            box.add(button)
        self.view = Gtk.TextView(editable=False, cursor_visible=False, monospace=True,
                                 wrap_mode=Gtk.WrapMode.WORD_CHAR, left_margin=5, right_margin=5)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(220)
        scroll.add(self.view)
        box.pack_start(scroll, True, True, 0)
        box.connect("destroy", self.destroyed)

    def destroyed(self, *_):
        self.closed = True

    def show(self, text):
        self.view.get_buffer().set_text(text)

    def click(self, _, action, button):
        try:
            argv = argv_of(action, self.domain)
        except ValueError as exc:
            self.report(str(exc))
            return
        if action.get("output"):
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
            button.set_sensitive(True)
        return False
