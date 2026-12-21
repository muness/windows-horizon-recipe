# Windows ARM workstation for Horizon

Run a Windows 11 ARM VM on an ARM64 Linux KVM host as a workstation for virtual-desktop (VDI) clients. One VM can serve one client or several: each client's VPN can run on the host in its own network namespace and reach the guest as its own network card, so a full-tunnel VPN does not cut off the others. Omnissa Horizon Client and the Zoom VDI endpoint plugin run inside Windows, with Cisco Secure Client either there or on the host. The host supplies PipeWire audio, an optional camera, a local Remmina console, and a tray and controls window. Set the VPN gateway and Horizon broker using that client’s onboarding instructions.

See the [reproduction audit and handoff checklist](REPRODUCTION.md) for verified components, optional integrations and first-client acceptance tests.

## What it does

"Status" says what has been run on the reference machine (an Apple M2 Max running Linux). Anything not listed as run is untested.

| Capability | What you get | Status |
| --- | --- | --- |
| **Several VDIs in one VM** | Horizon Client sessions for more than one client in a single guest. Give each client's VPN its own NIC (below) so one full-tunnel VPN cannot take over the guest's routes or DNS. The default recipe is still one VM per client; a shared VM also shares clipboard, disk and session state between clients, so check each client's policy first. | One VDI reached through a host-side VPN NIC while the ordinary NIC kept the internet. Two VPNs or two simultaneous VDIs have not been run. |
| **Zoom VDI** | The client-approved Zoom VDI Universal Plugin for Windows ARM64 in the guest, paired with Zoom in the remote desktop, with the camera and microphone from the host. | Plugin build 27210 and Horizon 8.20.0 installed on the reference guest; confirm pairing under Zoom's **Statistics → VDI** ([guide](media/README.md)). |
| **VPNs in Linux network namespaces** | Run each VPN client on the host, in its own namespace, and attach it to the guest with passt as an extra NIC. The guest keeps the ordinary NIC's default route and sends only private ranges and the VPN's DNS suffix through the VPN NIC. Each `[[vpn]]` entry in the profile adds a NIC at every start, plus a tab of buttons in the controls window. [VPN.md](VPN.md) | Cisco Secure Client run this way, as the guest's only NIC and as a second NIC. The example scripts use fixed unit, namespace and link names, so a second VPN needs a copy of them under other names. The profile side takes any number of entries; only one has run. |
| **Managing the VM over SSH** | Run PowerShell scripts in the guest as administrator, and put files in with a swapped-in CD, without typing into the viewer or needing a working clipboard. The profile's `management_ssh_port` forwards a loopback port to the guest's OpenSSH on the **ordinary** NIC (not the VPN NIC) at every start; access is key-only. [MANAGEMENT.md](MANAGEMENT.md) | Working: the guest's network state, routes and agent installs were run this way. |
| **Webcam and BlurCam** | Three routes to a camera Windows can use: a USB video device in QEMU (Windows' inbox driver), a native VirtIO camera, and BlurCam, a host virtual camera with background blur that either route can read. [Audio and camera guide](media/README.md) | USB: QEMU enumerates the device on the host side; a Windows or Horizon call over it is a separate check. VirtIO: the tested path, see [media/virtio](media/virtio/README.md). |
| **Audio and camera switching** | The controls window changes the microphone and speaker routes, the camera source and blur while Windows runs, and saves device choices for the next start. At start, a missing audio device falls back to the host default and a missing camera is left off for that boot. | Run on the reference machine. |
| **Copy and paste** | Text copies between the Linux host and Windows both ways through the Remmina console. Needs the patched SPICE clipboard agent in the guest and a QEMU patch that relays the guest's clipboard to Remmina. | Both directions work by hand. Text only; characters outside Latin-1 become `?` toward the host; a client that owns the clipboard when it disconnects clears the guest's. Horizon's own clipboard policy governs the remote desktop. |
| **Tray and controls window** | Open the viewer, start, shut down and restart the VM gracefully, inspect devices and routes, and run VPN client buttons. | The controls ran on the reference machine, except the privileged VPN buttons (they ask for approval), which have not been clicked in the panel. |
| **Shut guests down with the host** | A small systemd service that asks running session guests to shut down, and waits, before the host stops your user manager. [examples/host-shutdown](examples/host-shutdown/README.md) | Enabled and active on the reference machine. Not yet seen shutting a Windows guest down at a real host shutdown. |
| **Agent skill** | [`skills/windows-horizon-vm`](skills/windows-horizon-vm/SKILL.md) teaches a coding agent (Claude Code and similar) to inspect, start, shut down, refit and run scripts in the VM, with its rules and the pitfalls above. Install: `ln -s "$PWD/skills/windows-horizon-vm" ~/.claude/skills/` (or your agent's skills directory). | Written from the working setup; not yet exercised by a fresh agent session. |
| **Performance skill** | [`skills/windows-horizon-vm-performance`](skills/windows-horizon-vm-performance/SKILL.md) teaches an agent to find why the VM feels slow: compare the guest's pixel size with the monitor first, measure CPU per Windows process and per QEMU thread (`examples/performance/vm-usage`), read a WorkSpaces session's transport and decoder, then apply and verify a change that needs a cold start. Install the same way. | Written from one diagnosis on the reference host; its measurements are from December 2026. |
| **Secure Boot and TPM guest** | A Windows 11 ARM64 install that passes Setup's checks, with a software TPM and enrolled Secure Boot variables. [REPRODUCTION.md](REPRODUCTION.md) | Windows 11 Pro installed unattended to a fresh disk and reached first-run setup. |

## Build a new client VM

1. On the host, install libvirt with its session QEMU driver, ARM64 QEMU with KVM, PipeWire and VNC support, qemu-img, swtpm, AArch64 EDK2 firmware, Remmina with its VNC plugin, Python 3.11+ and the Python GObject/AT-SPI bindings. The reconnect helper uses the desktop user’s systemd and accessibility buses. Verify access with `virsh -c qemu:///session list` and check that `/dev/kvm` is accessible to your user.
2. Obtain Windows 11 ARM64 installation media, an appropriate Windows license and a driver ISO containing **signed ARM64** NetKVM and VirtIO GPU drivers. Check the architecture inside your ISO. The Windows installer uses its built-in NVMe storage driver. [Microsoft ARM64 installation media](https://www.microsoft.com/software-download/windows11arm64) · [VirtIO Windows ARM64 driver manifest](https://github.com/virtio-win/kvm-guest-drivers-windows/blob/master/win11_arm64.ddf)
3. Copy `profile.example.toml` to `profile.toml`. Choose a fresh VM name and directory. Set the executable, firmware code, matching blank VARS template and ISO paths for this host. Check the machine version against `qemu-system-aarch64 -machine help`. Start with default audio and an empty camera setting, or build the camera-enabled QEMU below.
4. From the repository run the following. Substitute your configured domain name for `client-a-work` in the virsh commands. `prepare` creates a fresh UUID, private directory, firmware variables and a sparse 100 GiB disk. The Windows ISO has first boot priority during installation.

   ```sh
   ./recipe prepare
   ./recipe render --install-media > install.xml
   virsh -c qemu:///session define --validate install.xml
   ./recipe open
   ```

5. Boot the installer, install Windows to the NVMe disk and load the ARM64 NetKVM driver when Windows requests networking. On subsequent installation reboots allow Windows to boot from disk. Before ejecting the discs, copy the driver directories and any client installers to Windows as described in the handoff checklist. Once installed, shut Windows down normally, then remove the install ISOs from the definition and start the same disk again.

   ```sh
   ./recipe render > domain.xml
   virsh -c qemu:///session define --validate domain.xml
   ./recipe open
   ```

6. Install the signed ARM64 VirtIO display driver and its Windows resize service. Stage the files from the driver ISO before ejecting it, or use a separate driver ISO later. From an elevated Windows shell, `pnputil /add-driver X:\path\to\ARM64\*.inf /subdirs /install` installs drivers from your staged directory. Verify the GPU in Device Manager and the resize service with `Get-Service vgpusrv`. See the helper build notes below if display changes do not stick.
7. Install the client-provided **Windows ARM64 Cisco VPN**, **Windows Horizon Client** and **compatible Zoom VDI Universal Plugin for Windows ARM64**. Configure the assigned gateway and broker and enroll MFA through that client. Start Cisco, authenticate, open Horizon, then check Zoom inside the remote desktop under **Settings → Statistics → VDI**. A connected plugin confirms the endpoint and remote Zoom desktop paired. [Zoom’s VDI statistics guide](https://support.zoom.com/hc/en/article?id=zm_kb&sysparm_article=KB0066789)

For microphone and speaker routing, raw camera setup, BlurCam installation, live source switching and end-to-end tests, see the [audio and camera guide](media/README.md).

## Tray applet

After preparing and defining the VM, run `./recipe tray --profile profile.toml` from your graphical session. The tray needs a StatusNotifier host, system Python with dbus-python, PyGObject and GTK 3, plus `pw-dump` (PipeWire), `pactl` (PipeWire-Pulse), `udevadm`, `v4l2-ctl` and `notify-send`. Run `./recipe install-desktop --profile profile.toml` to install the per-client application launchers (the VM and its **Controls** window) and start the tray on future desktop logins. Opening the controls does not start Windows. Keep the checkout and profile at their installed paths. Use one tray per domain.

Click the tray icon to start or open Windows. Right-click it and choose **Controls** to open the panel. Each `[[vpn]]` entry in the profile adds a "<name> VPN" tab of buttons to that panel (a host-side VPN client, its status checks) and, with a `socket`, another VPN-backed NIC at each start. `management_ssh_port` forwards a loopback port to the guest's SSH; see `profile.example.toml`, [VPN.md](VPN.md) and [MANAGEMENT.md](MANAGEMENT.md).

The power controls show the VM state. **Start** boots without opening a viewer; click the tray icon when you want the desktop. **Shut Down** asks Windows to shut down gracefully. **Restart** shuts Windows down and starts it again, so saved device changes take effect. Neither action forces power off.

| Tab | What you can change |
| --- | --- |
| **Audio** | Compare the live microphone/speaker routes with the saved choices. When Windows is off, host devices are still selectable for the next start. A missing capture stream does not block moving active playback, or vice versa. Use **Apply Audio Now** for live streams; **Save device choices for next start** persists the selection. |
| **Camera** | BlurCam input, blur and supported BRIO zoom apply live. To change the camera Windows sees, save the device choices and use **Restart**. |
| **Diagnostics** | Inspect host devices, configured guest hardware and observable live routes without opening a camera, recording the microphone, or sending keystrokes. Host-side evidence does not certify media or input inside a remote Horizon session. |

Saved audio and guest camera choices are written to the inactive VM definition and to `tray-media.json` in the VM directory for future renders.

**Tray lifetime.** The tray can start before libvirt. Its status probe uses a read-only connection with daemon auto-spawn disabled. When you explicitly open Windows, the launcher starts the domain from a separate systemd user scope. That scope lasts while its processes are alive, including a session daemon it starts. The same isolation applies to actions opened from the tray.

**Upgrading an existing installation.** Updating these files cannot move a running QEMU process or libvirt daemon out of an older tray service’s control group. If you are unsure who owns a running guest, leave its tray running through the session. After a normal Windows shutdown, end the old desktop session and use the updated recipe on the next login.

Nothing resizes the guest on its own. The Controls window's **Display** tab sets the Windows screen size when you ask. It opens filled in with the pixel size of the monitor showing the viewer (on Hyprland); pick another monitor or type a size, apply it to the running VM, and optionally save it as the size Windows starts with. For pixel-matched ultrawide sizing and Windows virtual-desktop shortcuts, see the [viewer guide](VIEWER.md).

For a Windows ARM guest that needs RAMFB to boot, leave `ramfb = true` and set `secondary_display = "2240x1400"` after staging the signed ARM64 VirtIO display package. Apply the rendered runtime definition on a graceful guest shutdown. `./recipe view-gpu` opens the secondary Windows display through a private Unix socket; `./recipe view-boot` opens the original firmware console. The secondary head must be active in Windows Display Settings before it is useful. An inactive head can report its preferred pixel size without showing Windows. Remove `secondary_display` and restore the previous definition on a graceful shutdown to roll back; do not replace the VM disk, firmware variables, or TPM.

## Daily operation

Run `./recipe open` to start or focus the domain. For a missing saved webcam or pinned audio endpoint, it starts with temporary device settings and preserves the saved choices. Use `./recipe view` to open another viewer on an already running domain. Remmina uses the configured secondary display when its private socket is available; otherwise it connects to the loopback boot console. `./recipe install-desktop` installs one application-menu entry per domain and removes the old separate display and boot-console entries. Set `launcher_name` in the profile to change its menu name. For diagnostics, `./recipe view-gpu` and `./recipe view-boot` remain available. The helper watches the selected tab for VNC disconnect errors and invokes Reconnect while the domain is running. Change guest resolution with `./recipe resize --size 2560x1600`. This sends a shared VNC desktop-size request, which requires guest driver support. Close Remmina to leave Windows running, or use Windows Shut down. Each command accepts `--profile NAME.local.toml` for additional clients.

**Cold boot.** The reference Windows guest repeatedly logged Kernel-Boot event 29, failed Fast Startup, and took about 82 seconds to reach kernel boot. Turning Fast Startup off and setting the firmware menu timeout to zero brought the next observed startup down to a few seconds. For that symptom, run the following from elevated Windows PowerShell. The registry change disables hybrid shutdown and leaves hibernation available.

```powershell
Set-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power' HiberbootEnabled 0
bcdedit /set '{fwbootmgr}' timeout 0
```

**Sound.** HDA duplex provides Windows Speakers and Line In. Pick Linux PipeWire nodes in the profile if you need a fixed microphone or sink. Verify a Windows test sound and a microphone recording before testing a remote call. Moving to another dock can change node names.

**Full-tunnel VPN.** If the VPN Horizon needs cuts off the guest's other connections, run its client on the Linux host in a network namespace and give the guest a second NIC for it. [Approach, pitfalls and Cisco Secure Client example scripts](VPN.md).

**Managing the guest from the host.** To run scripts in Windows without typing into the viewer, forward a loopback port to the guest's OpenSSH and swap a small CD in to deliver the first script. [Setup, helper scripts and pitfalls](MANAGEMENT.md).

**Native VirtIO camera.** An ARM64 Windows driver can carry a 640×480 FaceTime HD feed through to Horizon and Zoom. The optional route uses a socket-activated Rust backend and a QEMU build with the VirtIO media frontend. [Build, install, verify and roll back](media/virtio/README.md).

**USB camera on upstream QEMU 11.2.0-rc3 (Secure Boot guest).** Use USB Video Class so Windows can use its inbox camera driver; this does not need the VirtIO lab driver's test signer. Start with a fresh unpack of the signature-verified upstream `qemu-11.2.0-rc3.tar.xz`, not a running VM's QEMU tree. Install the PipeWire, slirp, OpenGL/virgl, SPICE protocol and camera conversion build dependencies described below. From the root of this recipe:

```sh
patchfile=$PWD/patches/camera/qemu-usb-video.patch
cd /path/to/fresh/qemu-11.2.0-rc3
git apply --exclude=hw/usb/trace-events "$patchfile"
# Only the final trace context was fork-specific. Reuse its trace declarations unchanged.
awk '/^diff --git / { trace = ($3 == "a/hw/usb/trace-events") }
     trace && /^\+usb_video_/ { print substr($0,2) }' "$patchfile" >> hw/usb/trace-events
mkdir build && cd build
../configure --target-list=aarch64-softmmu --enable-kvm --enable-slirp --enable-pipewire \
  --enable-vnc --enable-opengl --enable-virglrenderer --enable-spice-protocol \
  --enable-vhost-user --disable-docs --disable-werror
ninja qemu-system-aarch64
# The VNC console needs the keymaps as well; without them QEMU exits with "could not find keymap file".
ninja $(ninja -t targets all | grep -o '^pc-bios/keymaps/[^:]*')
./qemu-system-aarch64 -device help | grep '"usb-video"'
./qemu-system-aarch64 -machine none -videodev help
```

Set `emulator` to that binary, clear `virtio_camera_socket` and set `camera` to the FaceTime capture symlink under `/dev/v4l/by-path/` (`platform-384000000.isp-video-index0` on the M2 Max tested here). `v4l2-ctl -d DEVICE --list-formats-ext` reported NV12 at 640×480; QEMU `info usb` enumerated `QEMU USB Video Interface` on port 2 without opening a capture stream. That proves the host wiring, not a Windows or Horizon call. Apply on a cold guest boot, then verify a moving preview in Windows before relying on VDI redirection. No change to the guest's Secure Boot or TPM settings.

**Guest-to-host clipboard in Remmina.** QEMU's VNC server sends the guest's clipboard only to clients that use the VNC extended clipboard pseudo-encoding, and Remmina doesn't, so copy and paste worked host to guest only. `patches/clipboard/qemu-vnc-legacy-clipboard.patch` makes QEMU relay the guest's text to such clients with the original `ServerCutText` message (Latin-1; other characters become `?`). Apply it in the same QEMU tree before building: `git apply patches/clipboard/qemu-vnc-legacy-clipboard.patch`. [Details](MANAGEMENT.md#clipboard).

**Screen updates at high resolutions.** For an update narrower than the screen, QEMU's VirtIO GPU searched the guest framebuffer's page list from the start for every row. On the reference guest at 5120×2160 that took about half a core of QEMU's main thread, which also serves the user network, audio and input. `patches/display/qemu-virtio-gpu-partial-transfer.patch` goes through the list once per update and copies the same bytes: a nearly full-frame update at that size took 2.7 ms instead of 16.6 ms in a test of the loop alone. Apply it in the same QEMU tree before building: `git apply patches/display/qemu-virtio-gpu-partial-transfer.patch`.

**USB camera.** To build the camera-enabled QEMU for this guest, clone `https://github.com/steelbrain/qemu-reims-vgpu`, check out `d9f7889ea4c3615377a4c4d36d79a43dcc5cfa29`, and apply `patches/camera/qemu-usb-video.patch` from this repo. In an empty build directory inside that checkout run:

```sh
../configure --target-list=aarch64-softmmu --enable-kvm --disable-pvg --enable-gnutls --enable-vnc --disable-docs --disable-werror
ninja qemu-system-aarch64
# The VNC console needs the keymaps as well; without them QEMU exits with "could not find keymap file".
ninja $(ninja -t targets all | grep -o '^pc-bios/keymaps/[^:]*')
./qemu-system-aarch64 -device help | grep usb-video
./qemu-system-aarch64 -audiodev help
```

The reference binary also included the separate reims-vgpu library with PVG enabled. This Windows VM uses VirtIO GPU; the command above omits that optional dependency. Install the PipeWire and GnuTLS development files and the camera conversion dependencies (libturbojpeg ≥3, libswscale and libavutil) before configuring. The reference host used this custom build on Asahi Linux. Check for the PipeWire backend. Set `emulator` to the resulting executable. Set `camera` to a verified V4L2 capture device (physical camera or running virtual camera producer). On the reference host BlurCam produced frames on a v4l2loopback device. Verify the label and supported formats with `v4l2-ctl -d DEVICE --all`; device numbers can change across boots. The guest webcam uses USB port 2. With Windows powered off, render and redefine the domain to apply hardware changes. In Windows camera settings, confirm the preview moves before testing Horizon or Zoom.

**Saving a signed-in session.** HDA supports disk save/restore. The custom QEMU webcam crashed the VM when Windows opened a camera carried through a restore. The verified sequence booted without the USB webcam frontend, saved the signed-in VM to a private file, restored it, then hot-added the frontend to its V4L2 backend on port 2. That trial took 2.86 s to save and 2.40 s to restore. This recipe provides cold start as its normal workflow. Avoid a generic managed save with the webcam attached. A VM memory image is single-use once the writable guest disk advances and contains signed-in session data.

## Rebuilding the Windows helpers

The reference host needed a patched display helper to select the active VirtIO adapter. Apply `patches/display/virtio-display-resize.patch` to `https://github.com/virtio-win/kvm-guest-drivers-windows` at `47e330f26153619255c3190c6aa8810cd9e7b7fd`. From a separate empty output directory, run the corresponding `build.sh /path/to/xwin/splat /path/to/source` using clang-cl, lld-link and the ARM64 Windows SDK/CRT. Keep the matching original service EXE and signed kernel driver. Stop the resize service, back up its installed viogpuap.exe, replace that helper and restart the service.

Optional guest clipboard support uses the virtio serial driver and a guest clipboard agent. The reference build used `https://github.com/eshtek/vd_agent` at `ee66f6acef4fd3cdc031a924da1eee89fa15725a` with submodules initialized. Apply `patches/clipboard/spice-common-clipboard.patch` inside its spice-common submodule, then use the clipboard build.sh with the same argument convention. This is host-to-Windows clipboard. Horizon clipboard permissions are controlled by the client.

## Validation scope

The reference machine exercised cold boot, HDA input and output, webcam capture after hot attachment, live resize and automatic Remmina reconnect. The portable template is derived from its inactive libvirt XML. This repository excludes guest disks, firmware variables, TPM state, keys, client installers and connection details. Supply your own media, MFA, drivers and client-authorized software. A clean Windows installation from this generalized recipe is a separate validation step.

## Contributions and license

Tried another host OS, solved a dock or camera quirk, or wrote a setup script? Issues and pull requests are welcome. Include the host and guest versions and what you tested. [Contribution guide](CONTRIBUTING.md)

Original scripts, templates and documentation are available under the [MIT license](LICENSE). Bundled code and upstream patches retain their [third-party notices](THIRD_PARTY_NOTICES.md).
