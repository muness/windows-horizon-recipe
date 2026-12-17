# Keep a full-tunnel VPN off the guest

Some Horizon deployments require a VPN first. If that VPN is **full tunnel**, connecting it inside the Windows guest routes every connection of that guest through it. Then a second VDI, a meeting plugin or anything else that needs the plain internet stops working, and so do connections the VPN's policy doesn't allow.

This page describes another arrangement: run the VPN client **on the Linux host, in its own network namespace**, and give the guest a **second network card** that reaches only that namespace. The guest decides per destination what uses which card. The host's own networking is untouched.

```mermaid
flowchart LR
  subgraph guest[Windows guest]
    A[NIC 1: ordinary adapter<br/>default route]
    B[NIC 2: VPN adapter<br/>private ranges, VPN DNS]
  end
  A --> U[QEMU user network] --> Internet
  B --> P[passt] --> T[VPN client's tunnel]
  subgraph ns[host network namespace]
    P
    T
  end
  T --> Corp[Corporate network]
```

`examples/vpn-netns/` has reference scripts for Cisco Secure Client. They are examples, not part of the recipe's tooling.

## Status

What was run on the author's machine (Apple M2 Max, Linux with systemd-networkd and a user-session libvirt, QEMU 11.x, Windows 11 ARM64 guest, Cisco Secure Client 5.1 arm64):

- The client ran in the namespace and connected. Inside the namespace, the VPN's DNS resolved an internal name and an HTTPS request to it succeeded.
- passt in the namespace served a Windows guest as its **only** NIC: DHCP, DNS through the tunnel and TCP connections all worked, and Horizon Client in the guest reached its connection server.

The **two-NIC** variant also ran, using the author's earlier start script (the logic is now `tools/start-domain`, covered by unit tests but not yet run through the tray's Start) and the routes example (this recipe's generic copies of the namespace scripts are mechanical renames that were syntax-checked, not run as renamed). With the default route kept on the ordinary adapter and an NRPT rule for the VPN's DNS suffix, an internal name resolved through the VPN's DNS and a TCP connection to its HTTPS port succeeded from the VPN adapter. Without those two settings Windows queried both resolvers. In a capture, one lookup under the VPN's domain (a domain-controller SRV query) got an empty success from the ordinary resolver and records from the VPN's; Horizon Client reported a resolution error in that state, though its own lookup was not captured.

Not yet run: `reconnect-ms` after a passt restart. Treat all of it as a starting point.

**Caution.** Check your VPN administrator's rules first. Running the client on a different OS than the one your Horizon session uses can conflict with device-posture checks, supported-platform lists or acceptable-use terms. The vendor's Linux package is proprietary: take it from your administrator and keep it out of Git.

## 1. Run the client in a network namespace

Needs: `systemd-networkd` on the host, `/dev/net/tun`, root for setup, and the vendor's Linux package.

- **Namespace and uplink.** A veth pair. The host end is named `ve-*`, so systemd's stock `80-container-ve.network` gives it a DHCP server and masquerading. A NetworkManager instance inside the namespace takes DHCP from it, which gives the client a normal uplink.
- **Start the client from a transient system service** with `NetworkNamespacePath=` pointing at the namespace, so its network is the namespace's and its stop is a normal `systemctl stop`.
- **Keep the client off the host's files.** The service gets private tmpfs mounts for `/opt`, `/etc/NetworkManager`, `/run/NetworkManager`, `/var/lib/NetworkManager`, `/run/dbus` and `/run/systemd/resolve`. The client package is unpacked into the private `/opt`, and its own `postinst` (minus the service install) is run there. A private D-Bus daemon serves NetworkManager.
- **DNS.** When NetworkManager can't set the tunnel's DNS, the Cisco client renames `/etc/resolv.conf`. A bind-mounted file can't be renamed, so `/etc` becomes an overlay (host `/etc` read-only below, a tmpfs above) with the private NetworkManager directory re-attached on top.
- **Sign-in window.** Run the client's UI inside the namespace with `nsenter -m -n` and give it your Wayland socket. The client needs a local graphical session to authenticate.
- **Check before connecting.** The namespace should resolve the VPN gateway's name through its uplink *before* the tunnel exists. After connecting, expect a tunnel device (Cisco: `cscotun0`) and DNS servers from the VPN in the namespace's `/etc/resolv.conf`.

## 2. Reach the namespace with passt

[passt](https://passt.top/) turns a socket from QEMU into ordinary host sockets, so no privileges or routes are needed on the host. Start it **inside the namespace** (same `nsenter -m -n`, run as your user) and QEMU connects to its Unix socket.

One thing broke it silently. passt copies the guest's address and gateway from the interface that carries the namespace's first default route. A point-to-point tunnel device has **no gateway**, so passt had nothing to offer and **never answered DHCP**; Windows saw "Unidentified network" and a link-local address. Starting it with explicit addressing fixed it:

```sh
passt --foreground --ipv4-only \
  --address <tunnel address> --netmask <tunnel mask> --gateway <any unused on-link address> \
  --socket /run/user/$UID/vpn-passt.sock
```

The gateway can be made up; passt answers for it and everything leaves through the namespace's routes. `vpn-passt trial` starts a throwaway passt and prints what it would offer. The startup log should contain a `DHCP:` block with an address, mask and router. If it has none, a guest will never get a lease.

## 3. Give the guest a second NIC

Use QEMU's `stream` netdev, client side:

```json
{"type":"stream","id":"vpnnet","server":false,"reconnect-ms":1000,
 "addr":{"type":"unix","path":"/run/user/1000/vpn-passt.sock"}}
```

Things that mattered:

- **A running guest has no free PCIe hotplug slot** (the recipe's three root ports are full). Adding or changing a NIC means powering off and starting again. A Windows restart keeps the same QEMU process and doesn't count.
- **Add a root port** for the new NIC in the one-boot definition rather than reusing one.
- **Use JSON syntax for both new options.** A legacy `-device virtio-net-pci,...,bus=pci.1` failed with "Bus 'pci.1' not found" although libvirt's own JSON root port came earlier on the command line; the same device in JSON worked. The cause wasn't investigated.
- **`reconnect-ms`** is meant to let the NIC rejoin after passt restarts. Without it a restart of passt leaves a running guest's NIC disconnected for good. This option has not been tried yet.
- **Keep the saved definition untouched.** Add a `[[vpn]]` entry with `name = "Work"` and `socket = "/run/user/{uid}/vpn-passt.sock"` to the profile (one entry per VPN, each with its own passt socket and its own NIC, MAC = the first NIC's plus its position). `tools/start-domain` (what the tray's Start and `./recipe open` run) then builds the extra devices into a one-boot `virsh create` definition, as it does for detached devices, so the saved definition has only the ordinary NIC. If a socket doesn't exist yet it starts without that NIC and says so in its notes. The same entry's `[[vpn.actions]]` become buttons on a "Work VPN" tab in the controls window.
- **A distinct MAC** for the second NIC. Windows keeps one adapter per MAC, so the first NIC stays the same adapter it was.

## 4. Decide in the guest what uses which NIC

Both adapters get a default route by DHCP. Make the choice explicit (`guest-routes.example.ps1` does this):

- Give the VPN adapter a high interface metric so it never wins the default route.
- Add persistent routes for the private ranges you need through the VPN adapter's gateway. Private ranges work well: the first NIC's own network (`10.0.2.0/24` for QEMU's user network) is more specific and stays on-link.
- Add an NRPT rule so the VPN's DNS suffix resolves through the VPN's resolvers, and everything else through the ordinary adapter. The resolvers are in the VPN adapter's DHCP lease.

Which ranges the VPN really serves depends on your deployment. Start broad (RFC 1918) and narrow it once you know.

## Order of operations

Each step needs the one before it. The controls window's VPN tab lists them as numbered buttons and enforces the order: a button stays disabled (its tooltip says what it is waiting for) until the state it needs is really there, and shows a ✓ once its own result exists. The state is read live from the host, not remembered from clicks, so it stays right after a VPN drop, a passt restart or a VM restart. The profile declares the probes as `[[vpn.checks]]` (unprivileged commands, exit 0 = true) and the buttons name them in `requires`, `blocked_by` and `done` (see `profile.example.toml`).

1. **Start the VPN network** (namespace plus the VPN agent). The client can't connect without its agent.
2. **Open the VPN client and connect.** The tunnel device must exist and be up.
3. **Start the passt bridge.** passt copies its address from the tunnel, so it can't start before step 2 has finished.
4. **Start or restart the VM.** The second NIC is attached when the VM starts, and only if the passt socket already exists. A VM started earlier has one NIC; if you connect the VPN afterwards, restart it. (Restarting from the controls window is a graceful guest shutdown.)

Two probes matter beyond "is it running": the bridge counts as up only while passt's address matches the tunnel's current one (a reconnect often hands out a new address), and the NIC counts as attached only if the VM started after the bridge did. A check with `notify_lost` raises a desktop notification when it goes from true to false, and a button that runs to completion raises one when its command fails; the tray runs the watcher, so restart the tray after changing the profile. A check can also run a command when it becomes true (`on_gain`): the reference profile closes the Cisco window once connected, because that window has a Disconnect button that something pressed whenever another window opened, and the tunnel lives in the agent, not the window.

If the passt bridge restarts later, the NIC rejoins on its own (`reconnect-ms`). If the VPN reconnects with a different tunnel address, passt must be restarted (it fixes the address at start); restarting the VM afterwards is the sure way to renew the guest's lease.

## Pitfalls seen

- **`New-NetRoute -PolicyStore PersistentStore`** was rejected ("Invalid parameter"). Omit the parameter; the route is created without it and the example script does that.
- **Quoting through SSH into Windows PowerShell** broke even short commands (`$_`, nested quotes). Copy a `.ps1` to the guest and run it with `powershell -NoProfile -ExecutionPolicy Bypass -File`; the same goes for anything that must run in the logged-in user's session (use a scheduled task with an interactive principal).
- **Remmina's "Send clipboard content as keystrokes"** left a key stuck in the guest, which then repeated it. To get a first script into a guest with no working clipboard, put it on a small ISO and swap it into a USB CD drive with `change cd2 file.iso raw` (eject first if Windows doesn't see the new disc).
- **"Function not implemented" from libvirt.** After a long-running session, `virsh` failed on lock and token files with that error, and starting a guest failed. Restarting the session's `virtqemud` with no guests running fixed it. The daemon had a seccomp filter. The cause was not established.
- **`virsh shutdown` can be ignored.** Windows didn't react to the ACPI request for four minutes. Shutting down from inside Windows worked.
- **Display size after a one-off launch.** The guest came back at its default size. Running `tools/fit-vnc-window WIDTHxHEIGHT unix:$XDG_RUNTIME_DIR/DOMAIN-gpu.sock` set it again. The tray's *Fit to window* probably doesn't refit a viewer window it already fitted; not tested.
- **QEMU's `screendump` failed** to create files with "Function not implemented" in the same session, so no screenshots were available from QEMU while it was in that state.

## Other VPN clients

The pattern is client-neutral: anything that runs in a Linux network namespace and creates a tunnel device can sit where Cisco Secure Client sits. WireGuard and OpenConnect need far less than the Cisco client (no private mounts or D-Bus; a `wg` interface moved into the namespace is enough). Keep steps 2 to 4 the same; for step 2, use whatever the tunnel device is called.
