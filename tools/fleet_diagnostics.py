#!/usr/bin/python3
"""Fleet VDI host & guest diagnostic checks for windows-vdi.

    fleet_diagnostics.py              check live screenferry-vdi and screenferry-win-vdi health
"""
import base64
import json
import re
import subprocess as sp
import sys
import xml.etree.ElementTree as ET

ORDER = ("problem", "note", "ok")


def out(*command):
    try:
        done = sp.run(command, capture_output=True, text=True, timeout=10)
    except (OSError, sp.SubprocessError):
        return None
    return None if done.returncode else done.stdout.strip()


def passt_service_findings(active, unit_text, version_line):
    if active != "active":
        yield ("problem", f"win-vdi-passt.service is {active or 'not active'}.")
    else:
        yield ("ok", "win-vdi-passt.service is active.")

    if "--mtu 1500" not in (unit_text or ""):
        yield ("note", "win-vdi-passt.service does not pin --mtu 1500 (may break WAN QUIC/UDP PMTUD on MTU 9000 hosts).")
    else:
        yield ("ok", "win-vdi-passt.service pins --mtu 1500.")

    match = re.search(r"\b(20\d{2})[_-]\d{2}[_-]\d{2}\b", version_line or "")
    if not match or int(match.group(1)) < 2025:
        yield ("problem", f"win-vdi-passt binary ({version_line or 'unknown'}) is older than 2025 and may add ~500 ms TCP stalls.")
    else:
        yield ("ok", f"win-vdi-passt binary is current ({version_line.splitlines()[0].strip()}).")


def domain_xml_findings(xml_text):
    root = ET.fromstring(xml_text)
    primary = root.find("./devices/video/model[@primary='yes']")
    res = primary.find("resolution") if primary is not None else None
    if res is None or int(res.get("x", 0)) < 3840 or int(res.get("y", 0)) < 2160:
        yield ("note", "Inactive win-vdi primary <video> does not set <resolution x='3840' y='2160'/> (guest will boot at a smaller default).")
    else:
        yield ("ok", f"Inactive win-vdi primary <video> boots at {res.get('x')}x{res.get('y')}.")

    hostdevs = root.findall("./devices/hostdev")
    if hostdevs:
        yield ("note", f"Inactive win-vdi XML still defines {len(hostdevs)} <hostdev> PCI passthrough device(s).")
    else:
        yield ("ok", "Inactive win-vdi XML has no stale PCI <hostdev> passthrough entries.")


def horizon_shortcut_findings(shortcuts):
    if not shortcuts:
        yield ("note", "No Omnissa Horizon Client shortcuts found to check.")
        return
    missing = [path for path, args in shortcuts.items() if "windowlarge" not in (args or "").lower()]
    if missing:
        yield ("note", f"Horizon shortcut(s) missing -desktopLayout windowLarge: {', '.join(missing)}")
    else:
        yield ("ok", f"All {len(shortcuts)} Horizon shortcut(s) launch with -desktopLayout windowLarge.")


def check_live(vdi_host="screenferry-vdi-admin", win_host="screenferry-win-vdi"):
    vdi_py = r"""
import json, subprocess
def run(*cmd):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
    return r.stdout.strip() if r.returncode == 0 else ""
active = run("sudo", "-n", "-u", "vdi", "env", "XDG_RUNTIME_DIR=/run/user/1001",
             "systemctl", "--user", "is-active", "win-vdi-passt.service")
unit = run("sudo", "-n", "-u", "vdi", "cat", "/home/vdi/.config/systemd/user/win-vdi-passt.service")
exe = ""
for line in unit.splitlines():
    if line.startswith("ExecStart="):
        exe = line.split("=", 1)[1].strip().split()[0]
        break
ver = run(exe, "--version").splitlines()[0] if exe else ""
xml = run("sudo", "-n", "-u", "vdi", "virsh", "-c", "qemu:///session", "dumpxml", "--inactive", "win-vdi")
print(json.dumps({"active": active, "unit": unit, "version": ver, "xml": xml}))
"""
    vdi_b64 = base64.b64encode(vdi_py.encode("utf-8")).decode("ascii")
    raw = out("ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", vdi_host,
              f"python3 -c \"import base64; exec(base64.b64decode('{vdi_b64}'))\"")
    found = []
    if not raw:
        found.append(("note", f"Could not reach {vdi_host}."))
    else:
        data = json.loads(raw)
        found.extend(passt_service_findings(data["active"], data["unit"], data["version"]))
        if data["xml"]:
            found.extend(domain_xml_findings(data["xml"]))

    ps = r"""
$ws = New-Object -ComObject WScript.Shell
$res = @{}
foreach ($p in @(
  'C:\ProgramData\Microsoft\Windows\Start Menu\Programs\Omnissa Horizon Client.lnk',
  'C:\Users\Public\Desktop\Omnissa Horizon Client.lnk'
)) {
  if (Test-Path $p) { $res[$p] = [string]$ws.CreateShortcut($p).Arguments }
}
$res | ConvertTo-Json -Compress
"""
    enc = base64.b64encode(ps.encode("utf-16le")).decode("ascii")
    raw_win = out("ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", win_host,
                  f"powershell -NoProfile -EncodedCommand {enc}")
    if not raw_win:
        found.append(("note", f"Could not reach {win_host}."))
    else:
        line = next((ln for ln in reversed(raw_win.splitlines()) if ln.strip().startswith("{")), "")
        if line:
            found.extend(horizon_shortcut_findings(json.loads(line)))
    return sorted(found, key=lambda item: ORDER.index(item[0]))


if __name__ == "__main__":
    findings = check_live()
    print("\n".join(f"{lvl:<9}{msg}" for lvl, msg in findings))
    sys.exit(any(lvl == "problem" for lvl, _ in findings))
