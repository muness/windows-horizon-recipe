---
name: windows-horizon-vm
description: Operate the Windows ARM VDI VM built by windows-horizon-recipe on an ARM64 Linux host: check state, start or shut down gracefully, refit the display, run PowerShell in the guest over SSH, put files in the guest, check VPN NICs and routes, and diagnose clipboard, audio and camera. Use when asked to manage, inspect, fix or change this VM, its Controls window, its VPN or its guest.
---

# Operating the Windows Horizon VM

The VM is a session libvirt domain (`virsh -c qemu:///session`). Everything about one VM is in its
profile (`profile.toml` in the recipe checkout, untracked): domain name, VM directory, optional
`[[vpn]]` entries and `management_ssh_port`. Read it first; never guess a domain name or a path.

## Rules

- **Ask before anything that cannot be undone:** forced power off (`destroy`), deleting the disk,
  VARS or TPM state, redefining the domain, reinstalling Windows. Normal shutdown is fine.
- **Never send keystrokes to Windows** to test something, and never capture a whole screen. If you need
  to look, capture only the viewer window's region, and delete the capture afterwards.
- **Never print the agent key or the profile's secrets.** `guest-ps` and `insert-iso` need no keys in
  your hands.
- Report only what you ran. A host-side check (device exists, route up) does not prove a call or a
  Horizon session works.

## State and power

```sh
virsh -c qemu:///session list --all
virsh -c qemu:///session domstate DOMAIN
```

- **Start** with the Controls window's Start, the tray, or `tools/start-domain DOMAIN --profile PROFILE`.
  Only `start-domain` attaches the `[[vpn]]` NICs and the SSH forward for that boot; plain
  `virsh start` leaves both out. It prints notes on stderr (missing VPN socket, camera left off).
- **Shut down** with `virsh -c qemu:///session shutdown DOMAIN` or the window's Shut Down. If the guest
  ignores it for more than a minute, its power-button action is probably not "Shut down": run
  `examples/guest-management/guest-power-button.ps1` through `guest-ps` and ask again. Do not escalate to
  `destroy` without asking.
- A change to NICs, devices or the profile's devices needs a cold start (shut down, then start), not a
  Windows restart: a restart keeps the same QEMU process.
- If libvirt answers "Function not implemented", stopping the session `virtqemud` with no guests
  running and letting it respawn has fixed it.

## Display

Nothing resizes the guest on its own. The Controls window's Display tab sets a size on request and can
save it as the size Windows starts with (the saved definition's VirtIO display resolution, also kept in
`tray-media.json` for `recipe render`).

**Slow or blurry? Compare sizes before anything else.** The guest's size should equal the pixel size of
the monitor showing the viewer (`hyprctl monitors -j`). Remmina scales a mismatch silently, and a guest
larger than the monitor was the main cost when this VM felt slow. The rest of that diagnosis is in the
`windows-horizon-vm-performance` skill. From a shell:

```sh
tools/fit-vnc-window --current unix:/run/user/$UID/DOMAIN-gpu.sock     # read the size
tools/fit-vnc-window 3840x1600 unix:/run/user/$UID/DOMAIN-gpu.sock     # set it
```

## Running things in the guest

Needs the profile's `management_ssh_port` and the one-time setup in `MANAGEMENT.md`. Set `GUEST_USER` to
the Windows account name (it often differs from the Linux one).

```sh
examples/guest-management/guest-ps SCRIPT.ps1 [ARGS...]     # runs as administrator
examples/guest-management/insert-iso DOMAIN cd2 FILE...     # files in as a CD labelled AGENT
```

- **Send a `.ps1` file, never an inline command.** Quoting through ssh into Windows PowerShell breaks.
- The forward lives in the QEMU process: after a cold start `start-domain` re-adds it; for a guest started
  another way add it with `virsh ... qemu-monitor-command DOMAIN --hmp 'hostfwd_add hostnet0 tcp:127.0.0.1:PORT-:22'`.
- With `passt = true` in the profile, `start-domain` runs the ordinary NIC on passt and the forward is one
  of passt's options: `hostfwd_add` does not apply. The enabled user unit `horizon-net-DOMAIN.socket` starts
  one passt (`horizon-net-DOMAIN@…`) per QEMU, including a QEMU libvirt restores after a host reboot.
- **Guest has no network at all on a passt boot:** `virsh ... qemu-monitor-command DOMAIN --hmp 'info network'`
  shows `passtnet0` with a connect error when QEMU started without that socket listening. Start the socket
  (`systemctl --user start horizon-net-DOMAIN.socket`), then `virsh ... managedsave DOMAIN` and
  `virsh ... start DOMAIN`: the restored QEMU connects and Windows keeps its session.
- A scheduled task that must run in the signed-in session needs the account's **SID** as principal.
- `New-NetRoute -PolicyStore PersistentStore` is rejected; use the default store and a startup task.
- Copy larger files with `scp` using the same key and port as `guest-ps`.

## VPNs and networking

- The ordinary NIC keeps the internet and the management SSH. Each `[[vpn]]` NIC reaches one VPN client
  running on the host in a network namespace (`VPN.md`). Windows should use metric 500 on that adapter,
  send only private ranges through it, and an NRPT rule for the VPN's DNS suffix; without those it queries
  both resolvers and name resolution fails.
- To check: the Controls window's VPN tab, the host-side `vpn-netns status` / `vpn-passt probe` scripts, and
  inside Windows `Get-NetAdapter`, `Get-NetRoute`, `Resolve-DnsName NAME`, `Test-NetConnection NAME -Port 443`
  (run via `guest-ps`).
- The namespace scripts and the privileged buttons need root through `pkexec`: say what will run and let
  the user approve each prompt.

## Clipboard, audio, camera

- Clipboard works both ways in Remmina when the guest runs the patched SPICE agent (`vdservice`) and QEMU
  has `patches/clipboard/qemu-vnc-legacy-clipboard.patch`. Text only. A viewer that owns the clipboard when
  it disconnects clears the guest's.
- Audio and camera choices live in the Controls window (Audio, Camera tabs) and the profile. A missing
  audio device falls back to the host default and a missing camera is left off for that boot.
- The Diagnostics tab reads host devices and routes without opening the camera or microphone.

## Tests

`/usr/bin/python3 -m unittest discover -s tests` in the recipe checkout (needs system Python with GObject and
dbus-python; a mise or venv Python lacks them).
