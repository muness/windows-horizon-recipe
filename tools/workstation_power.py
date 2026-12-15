"""GTK workstation power controls and their independently scoped action worker."""
import fcntl
import os
from pathlib import Path
import subprocess
import sys
from threading import Thread
import time
import tomllib
from uuid import UUID

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk

TOOLS = Path(__file__).resolve().parent
VIRSH = ("virsh", "-q", "-c", "qemu:///session")
ERRORS = (OSError, ValueError, subprocess.SubprocessError)
REQUIRED = {"start": "shut off", "resume": "paused", "shutdown": "running", "restart": "running"}
LABELS = {"shut off": "Powered off", "in shutdown": "Shutting down", "pmsuspended": "Suspended"}


def run(args, *, readonly=False, timeout=10):
    env = {**os.environ, "LC_ALL": "C"}
    if readonly:
        env["LIBVIRT_AUTOSTART"] = "0"
    result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                            env=env, timeout=timeout)
    if result.returncode:
        raise ValueError(result.stderr.strip() or f"{args[0]} exited with status {result.returncode}")
    return result


def state_of(domain, expected_uuid):
    # One snapshot, by UUID: a replacement VM with the same name is not our VM.
    identity = str(UUID(expected_uuid))
    info = run([*VIRSH, "--readonly", "dominfo", identity], readonly=True, timeout=4).stdout
    fields = dict((k, v.strip()) for k, sep, v in (line.partition(":") for line in info.splitlines()) if sep)
    if fields.get("UUID") != identity or fields.get("Name") != domain:
        raise ValueError("VM identity does not match the profile")
    if not fields.get("State"):
        raise ValueError("Libvirt did not report a power state")
    return fields["State"]


def perform(action, profile, domain, expected_uuid):
    """Run *inside* a user scope; never start libvirt or QEMU in the panel's service."""
    identity = str(UUID(expected_uuid))
    cfg = tomllib.loads(profile.read_text())
    directory = Path(cfg.get("directory", "")).expanduser()
    if (cfg.get("domain") != domain or not cfg.get("directory") or
            str(UUID((directory / "domain.uuid").read_text().strip())) != identity):
        raise ValueError("The profile's VM identity has changed; reopen the panel")

    runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    # The file persists; flock releases on worker exit, including abnormal exit.
    with (runtime / f"workstation-power-{identity}.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("Another power action is already in progress") from exc
        state = state_of(domain, identity)
        if state != REQUIRED[action]:
            raise ValueError(f"Cannot {action}: the VM is {state}")
        if action in ("shutdown", "restart"):
            run([*VIRSH, "shutdown", identity])
            deadline = time.monotonic() + 90
            while (state := state_of(domain, identity)) != "shut off":
                if state not in ("running", "idle", "in shutdown"):
                    raise ValueError(f"VM is {state}; taking no further action")
                if time.monotonic() >= deadline:
                    raise ValueError("Windows has not shut down after 90 seconds; taking no further action")
                time.sleep(1)
            if action == "shutdown":
                return "VM powered off."
        if action == "resume":
            run([*VIRSH, "resume", identity])
            note = ""
        else:
            # Shares the recipe's one-boot detached-device fallbacks; no viewer. A profile that
            # needs a different start (an extra NIC, say) sets start_command; {domain} is the UUID.
            command = cfg.get("start_command")
            if command is None:
                argv = [TOOLS / "start-domain", identity]
            elif isinstance(command, list) and command and all(isinstance(a, str) for a in command):
                argv = [a.replace("{domain}", identity) for a in command]
            else:
                raise ValueError("start_command in the profile must be a list of arguments")
            note = run(argv, timeout=60).stderr.strip()
        state = state_of(domain, identity)
        if state != "running":
            raise ValueError(f"VM reported {state} after {action}")
        return {"resume": "VM resumed.", "start": "VM started.", "restart": "VM restarted."}[action] + (
            " " + note if note else "")


def in_background(work, done):
    def worker():
        try:
            value, error = work(), ""
        except ERRORS as exc:
            value, error = None, str(exc)
        GLib.idle_add(done, value, error)
    Thread(target=worker, daemon=True).start()


class Power:
    """Report changed virsh states (or 'unavailable') on the GTK main thread."""
    def __init__(self, box, profile: Path, domain: str, expected_uuid: str, on_state, report):
        self.box, self.profile = box, profile
        self.domain, self.uuid = domain, expected_uuid
        self.on_state, self.report = on_state, report
        self.closed = self.polling = self.busy = False
        self.generation = 0
        self.state = None
        self.label = Gtk.Label(label="Checking power state…", xalign=0, wrap=True)
        box.add(self.label)
        row = Gtk.Box(spacing=6)
        box.add(row)
        self.buttons = {}
        for action, title in (("start", "Start"), ("shutdown", "Shut Down…"), ("restart", "Restart…")):
            button = Gtk.Button(label=title)
            button.set_sensitive(False)
            button.connect("clicked", self.clicked, action)
            row.add(button)
            self.buttons[action] = button
        box.add(Gtk.Label(label="Restart shuts Windows down, then starts the VM with saved device choices. "
                                "It does not open a viewer.", xalign=0, wrap=True))
        box.connect("destroy", lambda *_: self.close())
        self.timer = GLib.timeout_add_seconds(3, self.poll)
        self.poll()

    def close(self):
        if not self.closed:
            self.closed = True
            GLib.source_remove(self.timer)
        # Never terminate a scoped action (or its guest) when its UI goes away.

    def poll(self):
        if self.closed:
            return False
        if not self.polling:
            self.polling = True
            generation = self.generation
            def received(state, error):
                self.polling = False
                if self.closed:
                    return
                if generation != self.generation:
                    self.poll()  # Old sample from before an action finished.
                    return
                state = state or "unavailable"
                text = LABELS.get(state, state.capitalize())
                self.label.set_text("VM: " + text + (" · " + error if error else ""))
                changed = self.state != state
                self.state = state
                self.update_buttons()
                if changed:
                    self.on_state(state)
            in_background(lambda: state_of(self.domain, self.uuid), received)
        return True

    def update_buttons(self):
        self.buttons["start"].set_label("Resume" if self.state == "paused" else "Start")
        for name, button in self.buttons.items():
            action = "resume" if name == "start" and self.state == "paused" else name
            button.set_sensitive(not self.busy and self.state == REQUIRED[action])

    def clicked(self, _button, action):
        if action == "start" and self.state == "paused":
            action = "resume"
        if self.closed or self.busy or self.state != REQUIRED[action]:
            return
        if action in ("shutdown", "restart"):
            title = "Restart" if action == "restart" else "Shut down"
            dialog = Gtk.MessageDialog(transient_for=self.box.get_toplevel(), modal=True, destroy_with_parent=True,
                                       message_type=Gtk.MessageType.QUESTION, text=f"{title} {self.domain}?")
            detail = "Save your work in Windows before continuing."
            if action == "restart":
                detail += " Once Windows shuts down, the VM will start with saved device choices, even if you close this panel."
            dialog.format_secondary_text(detail)
            dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
            dialog.add_button(title, Gtk.ResponseType.OK)
            dialog.set_default_response(Gtk.ResponseType.CANCEL)
            confirmed = dialog.run() == Gtk.ResponseType.OK
            dialog.destroy()
            if not confirmed or self.closed or self.state != REQUIRED[action]:
                return
        self.busy = True
        self.update_buttons()
        self.report({"start": "Starting VM…", "resume": "Resuming VM…", "shutdown": "Waiting for Windows to shut down…",
                     "restart": "Waiting for Windows to shut down, then starting the VM…"}[action])
        args = ["systemd-run", "--user", "--scope", "--collect", "--quiet", "--", sys.executable,
                str(Path(__file__).resolve()), action, str(self.profile), self.domain, self.uuid]
        # Hand off before returning to the event loop: an immediate close must
        # not race a background thread that hasn't launched the worker yet.
        try:
            process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, text=True, start_new_session=True)
        except OSError as exc:
            self.finished(None, str(exc))
            return
        def completed():
            out, err = process.communicate()
            if process.returncode:
                raise ValueError(err.strip() or f"Power action exited with status {process.returncode}")
            return out.strip()
        in_background(completed, self.finished)

    def finished(self, message, error):
        if self.closed:
            return
        self.generation += 1
        self.busy = False
        # Don't enable controls for the old state; a fresh sample updates them.
        self.report(error or message)
        self.poll()


if __name__ == "__main__":
    action, profile, domain, identity = sys.argv[1:]
    if action not in REQUIRED:
        sys.exit("Unknown power action")
    try:
        print(perform(action, Path(profile), domain, identity))
    except ERRORS as exc:
        sys.exit(str(exc))
