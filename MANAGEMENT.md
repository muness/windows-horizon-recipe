# Manage the Windows guest from the host

Setting up Horizon Client, a VPN route or a driver in the guest means typing into a window. This page sets up a way to run scripts in the guest from the host instead: OpenSSH Server in Windows, reached through a loopback port that QEMU forwards, with a key only the host holds. The same channel works for a person at a shell, a script or a coding assistant.

**Caution.** This gives whoever holds the key an administrator shell in a guest that may hold your Horizon, VPN and mail sign-ins. Keep the key readable only by you. Check your client's rules on remote management of an endpoint before enabling it. Everything below is reachable only from the host's loopback, and the guest accepts it only from QEMU's user network.

Reference scripts are in `examples/guest-management/`.

## How it fits

- The guest's **ordinary NIC** is QEMU's user network (guest `10.0.2.15`, gateway `10.0.2.2`). A forward in QEMU's monitor maps host `127.0.0.1:2222` to guest port 22. Connections reach the guest from `10.0.2.2`.
- The guest's firewall rule for SSH accepts only `10.0.2.2`. If the guest also has a [VPN adapter](VPN.md), nothing listens for it.
- The host holds an ed25519 key (`agent_ed25519` in a private directory). The guest accepts only that key; password logins are off.
- `guest-ps` copies a `.ps1` file to the guest and runs it as an administrator.

## Set it up once

1. On the host, make a key: `ssh-keygen -t ed25519 -N '' -C guest-agent -f ~/.local/share/windows-horizon-guest/agent_ed25519` in a directory with mode 700.
2. Put the public key's first two fields into `examples/guest-management/guest-ssh-bootstrap.example.ps1`.
3. Get the script into the guest **without a working clipboard**. Build a tiny CD and swap it into the running guest's removable drive: `insert-iso DOMAIN cd2 guest-ssh-bootstrap.example.ps1` (use a drive name from `info block` in the QEMU monitor; the recipe's setup CD drive works). Windows shows a CD drive labelled `AGENT`. In an administrator PowerShell, type one line (the drive letter is whatever Explorer shows):
   ```
   powershell -NoProfile -ep bypass -f D:\guest-ssh-bootstrap.example.ps1
   ```
   The script installs OpenSSH Server (a Windows Update download), writes the key, sets the firewall rule and starts the service.
4. Set `management_ssh_port = 2222` in the profile. `tools/start-domain` then forwards that host loopback port to guest port 22 at every start. The forward lives in the QEMU process, so it is added after each start; for a guest that is already running, add it once by hand:
   ```sh
   virsh -c qemu:///session qemu-monitor-command DOMAIN --hmp 'hostfwd_add hostnet0 tcp:127.0.0.1:2222-:22'
   ```
5. `export GUEST_USER=<your Windows account name>` (it often differs from your Linux name; read it from the path in a PowerShell prompt) and try: `examples/guest-management/guest-ps some-script.ps1`.

## The ordinary NIC on passt

QEMU's user network does its work on QEMU's main thread, next to the display and audio. Set `passt = true` in the profile to give the ordinary NIC to [passt](https://passt.top/), a separate process, instead. Nothing changes in the guest: passt gets the user network's addresses (guest `10.0.2.15`, gateway `10.0.2.2` with the same MAC address, DNS `10.0.2.3`), so Windows sees the network it already knew and the firewall rule above still matches.

- `tools/start-domain` installs and enables two user units in `~/.config/systemd/user`: the socket `horizon-net-DOMAIN.socket`, and `horizon-net-DOMAIN@.service`, which runs one passt for each QEMU that connects. It then swaps the NIC in the one-boot definition, at the same MAC and PCI address. The saved definition keeps the user network, which is what plain `virsh start` gives. passt ends when QEMU does, and the forwarded port closes with it.
- The socket has to outlive the start because libvirt starts QEMU by itself too: it saves a running guest when the host shuts down and restores it at the next login. That QEMU still has the passt NIC, and without a listening socket the guest comes back with no network at all.
- The SSH forward becomes a passt option, written into the service unit, still on host loopback only. `hostfwd_add` does not apply to that boot.
- If passt is not installed or the socket does not start, that boot uses the user network and `start-domain` says so; `systemctl --user status horizon-net-DOMAIN.socket` has the reason.
- A start with `passt` no longer set removes both units.
- IPv4 only. DNS queries to `10.0.2.3` go to the first nameserver in the host's `/etc/resolv.conf`.

Tried on the reference guest: after a cold start on passt, Windows kept its address, gateway, DNS server and network profile, resolved names, reached the internet over TCP and ICMP, and answered the SSH forward five seconds after start. The forward listened on `127.0.0.1` only and closed when QEMU exited. It did not change how a VDI client's UDP transport behaved. A Windows guest saved and restored by libvirt with the socket listening came back with its session and its network. On a scratch domain, a restore got a new passt from the socket unit, and QEMU reconnected one second after a silent stand-in for passt was killed; that reconnect has not been tried with a running Windows guest.

## Things that went wrong

- **Don't type the script in.** Remmina's *Send clipboard content as keystrokes* left a key held down in the guest, so a letter repeated until the guest was reset. The CD swap needs no clipboard and no network.
- **A bare `change` didn't show the new CD in Windows.** Eject first, then change, which `insert-iso` does.
- **Quoting through SSH into Windows PowerShell breaks** even for short commands (`$_`, nested quotes). Always send a script file and run it with `-File`, which is what `guest-ps` does.
- **Make `virsh shutdown` work.** Windows may ignore the ACPI power button. `guest-power-button.ps1` sets its action to "Shut down" (run it with `guest-ps`; the bootstrap script already does this). It also makes the host-shutdown service work.
- **Run a script in the signed-in user's session** (to read that session's clipboard, say) with a scheduled task whose principal is the account's **SID** and logon type Interactive. A `DOMAIN\user` name failed with "No mapping between account names and security IDs" on the reference guest, whose profile is redirected to OneDrive (probably a Microsoft-account sign-in; not checked).
- **Your PowerShell profile prints an error on every call** if scripts are disabled for the guest. It is harmless; `guest-ps` filters those lines.

## Clipboard

Host-to-guest and guest-to-host clipboard needs a SPICE agent in the guest that speaks to QEMU's `qemu-vdagent` channel. The recipe's `patches/clipboard` builds one for ARM64 (README, *Rebuilding the Windows helpers*). The service from a guest-tools distribution plus that patched agent installed and ran in the signed-in session on the reference guest, and the agent's log showed the host's clipboard grab arriving after each host copy.

**Host to guest works** when tried by hand: copy on the host, paste in a Windows app. An automated paste test with the scheduled-task approach above did not see the copied text, so that test is not a reliable check. Test by hand, with the viewer window focused (on Wayland the viewer sees clipboard changes only while it has focus).

**Guest to host did not work without a QEMU change, and the cause is in QEMU's VNC server.** In `ui/vnc-clipboard.c`, an update to the clipboard is passed on only to clients that asked for the VNC *extended clipboard* pseudo-encoding; for others it is ignored. Remmina doesn't appear to ask for it (inferred from the behaviour; its VNC library's source wasn't checked). A small test client that did ask received the guest's clipboard notification right after a copy in Windows, which shows the guest agent and QEMU were doing their part. The fix is `patches/clipboard/qemu-vnc-legacy-clipboard.patch`: QEMU requests the guest's text and relays it to such clients with the original `ServerCutText` message (Latin-1, so other characters become `?`). It also registers every VNC client for clipboard updates at connect, which previously happened only for extended-clipboard clients. The patch applies to a pristine QEMU 11.2.0-rc3 and builds. With it, **copy and paste work in both directions in Remmina**, tried by hand. A bare legacy VNC client also received the guest's text as a `ServerCutText` message. One side effect: a VNC client that owns the clipboard when it disconnects now clears the guest's clipboard, because every client is a registered peer; a transient helper client (a resize tool) that never copies anything does not.

The CD swap above remains the way to move a file into the guest.
