# Reproducing the workstation for a second client

## Before installation

| Bring or decide | What the working installation used |
|---|---|
| Host | ARM64 Linux with KVM access for the desktop user, session libvirt, swtpm, PipeWire/WirePlumber, a graphical systemd user session and Remmina VNC. Hyprland provides focus reuse and fit-to-window. |
| Compute and storage | Four vCPUs, about 8 GiB guest RAM and a 100 GiB sparse disk. Allow space for Windows updates and, separately, approximately guest RAM size for a disk save. The reference host pins vCPUs to cores 4–11; use the optional CPU set only after checking your host topology. |
| Firmware and QEMU | AArch64 EDK2 code **and a matching blank VARS file**. On the reference host these were extracted from the edk2-aarch64 package. The stock emulator offers virt-11.1, and the camera-enabled build offers virt-11.2. Use an exact machine type supported by the chosen binary and keep it stable once installed. |
| Installation media | Bootable Windows 11 ARM64 media, activation entitlement, signed Windows 11 ARM64 VirtIO drivers, and optionally a third read-only ISO for scripts and client software. |
| Client onboarding | Confirm Windows ARM endpoint support, access credentials, the VPN group URL, MFA method, broker URL, certificate enrollment/trust chain, endpoint posture requirements and the approved Horizon/Zoom plugin pair with the client. Some organizations supply a different VPN or require managed devices. |
| Device identity | Run prepare for each new VM. It generates a fresh disk, UUID, matching private NIC identity and private firmware variables. Libvirt provisions a separate TPM. A copied signed-in disk or memory image carries client state and is unsuitable as install media. |

The live guest reported activated Windows 11 Pro, a ready TPM and **Secure Boot off**. If the next client requires Secure Boot, a managed image, Intune compliance or attestation, verify an approved ARM64 firmware/key-enrollment and provisioning path with them before investing in the build.

For local validation, run `virsh -c qemu:///session list --all`, `test -r /dev/kvm && test -w /dev/kvm`, and inspect `"$emulator" -machine help`, `-device help`, and `-audiodev help` for the selected binary. The custom build needs usb-video for a camera. Verify `wpctl status -n` shows a microphone and sink. Test the virtual camera producer before attaching it. If your ARM host has restrictive KVM page-size or firmware requirements, confirm a disposable guest reaches UEFI before installing Windows.

## Getting files and drivers into Windows

The reference driver ISO contains these exact paths:

- `NetKVM/w11/ARM64/netkvm.inf`
- `viogpudo/w11/ARM64/viogpudo.inf`, `vgpusrv.exe` and `viogpuap.exe`
- `vioserial/w11/ARM64/vioser.inf`

The UTM guest tools ISO inspected on the host has the same directories beneath `Drivers/`. Check with `bsdtar -tf /path/to/drivers.iso`. Copy whole driver directories with their catalogs and binaries. The working guest reports signed drivers at 100.103.104.30200 for all three. This is a reference version, not a requirement to downgrade.

To stage the script and installers, make a private directory outside this repository, copy `guest/install-display.ps1`, your approved installers, and optionally the rebuilt ARM64 `viogpuap.exe` into it. Build a data disc with `xorriso -as mkisofs -iso-level 3 -J -R -o /path/to/setup.iso /path/to/staging-directory`. Set `tools_iso` before rendering the installation XML. The USB camera reserves port 2; install media use ports 3 and 4, and the optional setup disc uses port 1. Copy the setup files into the guest before ejecting the discs. This route also works before guest networking is configured.

At Windows setup's network step, load the NetKVM folder. Once at the Windows desktop, run the packaged script from an **elevated Windows PowerShell**. Substitute actual drive letters:

```powershell
D:\install-display.ps1 -DriverRoot E:\
# For the patched helper, use this invocation instead:
D:\install-display.ps1 -DriverRoot E:\ -ResizeHelper D:\viogpuap.exe
```

For UTM media, pass `E:\Drivers`. The script stages all three drivers and registers the automatic `vgpusrv` service with the matching helper in the same directory. The display INF installs its kernel driver; that alone does not install the user-mode resize service. Verify `Get-Service vgpusrv` and confirm the resolution changes in Windows itself.

For host↔VM clipboard, the reference used the VirtIO serial driver, an automatic LocalSystem `vdservice` and its companion patched ARM64 `vdagent.exe`. Use compatible service and agent binaries from your selected guest-tools distribution. The source/build notes are in README. Install both into one directory, register the service through its installer, and check `Get-CimInstance Win32_Service -Filter "Name='vdservice'"` to locate the active binaries before replacing a helper. Test Unicode text in each direction. The reference clipboard fix was verified in the virt-manager console; verify the selected Remmina build separately. Remote Horizon clipboard also depends on client policy. [UTM guest-tools installer source](https://github.com/utmapp/spice-nsis/blob/main/win-guest-tools.nsis)

## Client acceptance

1. In Windows, confirm Ethernet, GPU, camera and audio endpoint status. Apply updates/activation and the client’s required security or device enrollment. Verify a shutdown and cold start, both with the dock connected and unplugged.
2. Install client-provided packages before connecting to a full-tunnel VPN. On the reference guest the installed versions were Cisco VPN and DART 5.1.17.3394, Horizon 8.20.0 and Zoom ARM64 VDI plugin build 27210 with plugin management build 27220. Disk download names can differ from installed versions. Use the client’s current matrix.
3. Verify the **local guest** can record camera motion, play a sound and record the microphone. Verify the tray can open/focus the viewer, resize, select devices and reconnect after a display change. Compare current and saved audio routes, switch with **Apply Audio Now**, and check the guest framebuffer size in **Display**. Use the camera restart action only when a guest shutdown is appropriate.
4. Connect Cisco and complete MFA inside Windows. Open Horizon, sign in, start an assigned desktop, and verify Zoom's VDI connection and two-way audio/video during an actual meeting. Verify Linux host routing separately. Guest VPN network policy and session limits still apply.
5. Confirm the guest starts only when requested if that is your preferred workflow. Inspect `virsh -c qemu:///session dominfo DOMAIN` for Autostart and Managed save. The reference user's libvirt also sets `auto_shutdown_restore = 0` in its qemu.conf; that setting affects all domains for the user.

## Optional differences from the workstation

- **Guest management SSH.** The working machine has a loopback port forwarded to Windows OpenSSH with a fixed guest LAN address. It was used for diagnostics and opening Windows Camera settings from Linux. The recipe needs no SSH for installation, media controls or the viewer. Open Windows Settings → Bluetooth & devices → Cameras to preview inside the guest. For SSH, provision separate keys, port and guest address per VM, and follow client rules on management access.
- **Desktop integration.** The recipe exposes a per-profile tray, VM settings via optional virt-manager, host camera preview via ffplay, and graceful restart. The working host also has personalized desktop shortcuts, a TigerVNC fallback, a customized virt-manager clipboard wrapper and desktop-specific key mappings. Those integrations are outside the portable Remmina workflow. Install the per-profile desktop launcher and tray autostart with the README command.
- **Memory save.** The successful reference test saved a VM whose USB webcam frontend was absent, then attached it after restore. A plain save with the frontend attached crashed on subsequent camera access. This recipe's normal launch is a cold boot; disk save with a webcam is a separate maintenance workflow. Never replay an old saved RAM image against a disk that has since advanced.
- **Windows preferences.** The reference user disabled selected visual effects and consumer applications. Those choices and client-specific certificate material are intentionally local.

## What the audit exercised

A separate reduced-memory ARM KVM domain on the reference host reached EDK2 using stock QEMU, a fresh disk and firmware variables. QEMU enumerated the NVMe disk and the two read-only install media. A second run booted an ARM64 EFI application from a synthetic El Torito ISO. A third-media test verified all three USB storage devices can coexist and the VM can start with a missing camera and audio endpoint while preserving its saved device preferences. No fresh Microsoft Windows installation, corporate MFA enrollment, or second-client VDI call was performed.
