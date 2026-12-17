"""Profile-driven VPN steps without any GUI: the tabs, the argument expansion and the rules that
decide which step is available. Shared by the controls window and the tray's watcher."""
import os
import sys
from pathlib import Path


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
            for check in checks:
                if not set(check.get("notify_if", [])) <= set(names):
                    raise ValueError(f"notify_if of '{check['name']}' names an unknown check")
                gain = check.get("on_gain")
                if gain is not None and not (isinstance(gain, list) and gain and all(isinstance(a, str) for a in gain)):
                    raise ValueError(f"on_gain of '{check['name']}' must be a non-empty argument list")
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
