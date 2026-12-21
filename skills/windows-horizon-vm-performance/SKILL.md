---
name: windows-horizon-vm-performance
description: Find out why the Windows ARM VDI VM built by windows-horizon-recipe feels slow (laggy screen refresh, slow Horizon or Amazon WorkSpaces sessions, high CPU) and apply the fix. Use when asked to speed up, tune, profile or troubleshoot the performance of this VM, its display or its VDI clients, and before changing its CPUs, network, display size or QEMU build.
---

# Diagnosing a slow Windows Horizon VM

Read `windows-horizon-vm` first: its rules apply here (ask before anything irreversible, never send
keystrokes, never print keys, report only what you ran). All paths are in the recipe checkout.

The guest has no GPU: Windows composes the desktop, and each VDI client decodes its video, on the CPU.
So cost follows **pixels**. Measure before changing anything; most plausible-sounding causes were not it.

## 1. Check the pixel size first

Several agents looked at CPUs, memory, disk and the viewer and missed this. It was the largest single
cost and takes one command to see.

```sh
tools/fit-vnc-window --current unix:/run/user/$UID/DOMAIN-gpu.sock                    # what Windows renders
hyprctl monitors -j | jq -c '.[] | {name, width, height, scale}'                      # what the host can show
hyprctl clients -j | jq -c '.[] | select(.class == "org.remmina.Remmina") | {title, size, monitor}'
```

The guest size should equal the pixel size of the monitor showing the viewer. If it is larger, Windows,
the VDI client, QEMU and the viewer all process pixels nobody sees. If it is smaller, the picture is
upscaled and blurry. Nothing flags the mismatch:

- Remmina scales the picture to its window without saying so.
- Windows' own list of resolutions does not contain an ultrawide monitor's size, so a user picks the
  nearest listed one.
- Windows restores the size it stored for the virtual monitor, and the size at power-on comes from the
  saved definition (`secondary_display` in the profile), not from the monitor in use.

Fix it in the Controls window's **Display** tab: it opens filled in with the current monitor's size;
**Apply Display Size Now**, then **Save display size for next start**. From a shell:
`tools/fit-vnc-window WIDTHxHEIGHT unix:...` for the running VM. Ask before resizing a VM someone is
working in; the VDI sessions re-layout.

On the reference host a 5120×2160 guest on a 3840×1600 monitor cost QEMU's main thread 49% of a core.
At 3840×1600, with the same clients, it was 12–17%.

## 2. Measure where the CPU goes

```sh
examples/performance/vm-usage DOMAIN 120
```

Two minutes of CPU per process inside Windows and per QEMU thread on the host, in percent of one core,
plus which guest programs run under x64 emulation. Run it while the user does the slow thing, ask what
they were doing, and compare like with like: a 6-second sample of an unknown screen proves little.

| Host row high | Meaning | Next step |
|---|---|---|
| `main loop` | QEMU's own work: display copies, the user network, audio. It holds the lock everything else in QEMU waits on. | Profile it (below). |
| `vCPUs` | Windows and its programs. | Read the guest table: which process. |
| `vnc_worker`, `remmina` | The viewer path. | Was under 10% together; replacing VNC or Remmina would not have helped. |

Profile QEMU's main loop without stopping the VM. It needs `perf`; `nix build --no-link --print-out-paths
nixpkgs#perf` gives one without root. User-space samples only, which is all an unprivileged user gets:

```sh
perf record -F 299 --user-callchains -g -p QEMU_PID -o /tmp/q.perf -- sleep 6
perf report -i /tmp/q.perf --comm qemu-system-aar --no-children --stdio --sort dso,symbol -g none | head -30
```

Never attach `gdb` to a running VM: it stops the guest. If the profile is dominated by
`virtio_gpu_transfer_to_host_2d` and `iov_to_buf_full`, the QEMU build lacks
`patches/display/qemu-virtio-gpu-partial-transfer.patch` (README, *Screen updates at high resolutions*).

For an Amazon WorkSpaces session, read what the client negotiated:

```sh
guest-ps examples/performance/workspaces-session.ps1
```

## 3. What was found on the reference VM

Re-measure rather than trust these; they date from December 2026.

- **Both VDI clients are x64 programs under emulation**, and neither has a native ARM64 Windows build.
  Omnissa lists ARM64 devices as supported and ships x64 binaries.
- **No hardware video decode.** The client log says "Hardware H.264 decoder not found" and renders on
  Microsoft Basic Render Driver. The VirtIO display driver is display-only; this cannot be fixed in the
  guest.
- **Use the WorkSpaces app, not web access.** For the same work the app used about 33% of a core and
  Edge about 136%, although Edge is ARM64-native.
- **A call costs most of a core.** The Zoom VDI plugin held 75–89% of a core during a meeting and about
  1% otherwise. That is its normal cost, not a fault.
- **WorkSpaces falls back from QUIC to TCP.** The QUIC connection comes up and the far end closes the
  stream about five seconds later (`interrupted by the peer`, then `ServerUnreachable`). It behaved the
  same on QEMU's user network and on passt, so it is not this VM's network. Do not chase it locally.
- **passt for the ordinary NIC** (`passt = true`) works and is invisible to Windows, but carried only
  about 0.4% of a core of work. It is a tidy-up, not a speed-up.
- **Frame rate tops out in the mid-twenties.** The client's log never showed more than 27 frames a second
  in any minute, so a session at 22–27 is probably at the server's limit, not the VM's.

Not worth pursuing: more guest RAM (several GiB were free), disk (latency near zero), hugepages (the
host kernel has no transparent hugepages and was short of memory), GPU acceleration in the guest (no
ARM64 Windows driver), replacing VNC.

## 4. Apply a change that needs a cold start

A new QEMU binary, the vCPU count (`vcpus`), the start-up display size and `passt` take effect only when
QEMU itself restarts. A Windows restart keeps the same QEMU process.

1. **Build QEMU in a separate tree**, never the one the running VM uses. After `ninja
   qemu-system-aarch64` also build the keymaps (README): without them the VM does not start, with
   "could not find keymap file". Start the new binary once with `-vnc` before pointing a definition at it:
   ```sh
   NEW/qemu-system-aarch64 -machine virt -accel kvm -cpu host -m 512 -nodefaults \
     -bios /usr/share/edk2/aarch64/QEMU_EFI.fd -device virtio-gpu-pci -vnc unix:/tmp/t.sock -monitor stdio
   ```
2. **Keep a way back.** Save the definition first: `virsh -c qemu:///session dumpxml --inactive DOMAIN >
   VM_DIR/domain.before-CHANGE.xml`. Then change the profile, `./recipe render > domain.xml`, compare
   it with the saved one so only the intended lines differ, and `virsh ... define --validate domain.xml`.
   Defining is safe while the VM runs; it changes the next start only.
3. **Ask, then restart the way the Controls window does**, so QEMU stays in its own scope:
   ```sh
   systemd-run --user --scope --collect --quiet -- /usr/bin/python3 "$PWD/tools/workstation_power.py" \
     restart "$PWD/profile.toml" DOMAIN "$(cat VM_DIR/domain.uuid)"
   ```
   If the start fails the VM is off: read the error, fix it, and run the same command with `start`.
4. **Check what actually changed.** On the host: `readlink /proc/QEMU_PID/exe` and `-smp`, `-netdev`
   and `virtio-gpu-pci` in `/proc/QEMU_PID/cmdline`. In the guest, through `guest-ps`: CPU count,
   `Get-NetIPConfiguration`, a name lookup and a TCP connection out, the VPN adapter, the screen size.
   Then measure again with `vm-usage` under the same kind of use.

## Probes in the guest

- Read-only `.ps1` files through `guest-ps`, written to print names, counts and versions.
- Bound every probe. One that searched a temp folder recursively hung and burned three minutes of the
  guest's CPU. After a probe that timed out, look for its `powershell.exe` in the guest and stop it.
- `guest-ps` prints nothing until the script ends, so a host-side step cannot be timed from its output.
- Mask session identifiers and tokens when printing lines from a client's log.
- Delete what a probe leaves behind in the guest's temp folder and on the host.
