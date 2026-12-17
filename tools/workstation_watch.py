"""Desktop notifications when a `[[vpn.checks]]` state is lost, and commands when one is gained.

A check with `notify_lost = "message"` raises a notification when it goes from true to false
while the watcher is running. `notify_if = ["other"]` limits that to times when every named
check is true, so a dropped VPN doesn't also announce each thing that depended on it. A check
that is already false when the watcher starts stays quiet until it has been true once.

`on_gain = [argv...]` runs a command when a check goes from false to true (after
`on_gain_delay` seconds, default 0). A check that is true when the watcher starts does nothing:
only a change triggers it.
"""
import subprocess
from threading import Event, Thread, Timer

from workstation_steps import argv_of, vpn_tabs

INTERVAL = 5


def lost(previous, states, checks):
    """(summary message, ...) for checks that just went from true to false."""
    messages = []
    for check in checks:
        name = check["name"]
        if not (previous.get(name) and states.get(name) is False and check.get("notify_lost")):
            continue
        if all(states.get(other) for other in check.get("notify_if", [])):
            messages.append(check["notify_lost"])
    return messages


def gained(previous, states, checks):
    """The checks that just went from false to true and have an `on_gain` command."""
    return [check for check in checks
            if previous.get(check["name"]) is False and states.get(check["name"]) and check.get("on_gain")]


def run_checks(checks, domain, context):
    states = {}
    for check in checks:
        try:
            result = subprocess.run(argv_of(check, domain, context), stdin=subprocess.DEVNULL,
                                    capture_output=True, timeout=8)
            states[check["name"]] = result.returncode == 0
        except (OSError, subprocess.TimeoutExpired, ValueError):
            states[check["name"]] = False
    return states


class Watcher:
    def __init__(self, cfg, domain, context=None):
        self.domain, self.context = domain, context or {}
        self.vpns = [(title, checks) for title, _, checks in vpn_tabs(cfg)
                     if any(check.get("notify_lost") or check.get("on_gain") for check in checks)]
        self.stop = Event()

    def start(self):
        if self.vpns:
            Thread(target=self.loop, daemon=True).start()

    def loop(self):
        previous = {title: {} for title, _ in self.vpns}
        while not self.stop.is_set():
            for title, checks in self.vpns:
                states = run_checks(checks, self.domain, self.context)
                for message in lost(previous[title], states, checks):
                    subprocess.Popen(["notify-send", "-u", "critical", title, message])
                for check in gained(previous[title], states, checks):
                    argv = argv_of({"label": check["name"], "command": check["on_gain"]}, self.domain, self.context)
                    Timer(check.get("on_gain_delay", 0), subprocess.Popen, [argv],
                          {"stdin": subprocess.DEVNULL}).start()
                previous[title] = states
            self.stop.wait(INTERVAL)
