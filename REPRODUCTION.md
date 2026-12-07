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

### Windows ARM64 Setup freezes at “Start boot option” on Apple Silicon

On an M2 Max running Arch ARM (16 KiB pages), the Windows 11 26H2 ARM64 ISO was correctly attached, but the TianoCore screen stayed at `BdsDxe: starting Boot…`. VNC worked, yet the Windows language picker never appeared. On this host the fix was **use the firmware framebuffer (`ramfb`) instead of the default VirtIO GPU**. Changing the guest firmware alone did not fix the persistent VM. There was no need to replace the host firmware, modify Microsoft boot files, apply a WIM offline, or restore an old guest disk.

1. Verify the ARM64 ISO hash against **Microsoft's value for that release and language**. Use the install XML so the ISO has boot priority. The tested emulator was upstream [QEMU 11.2.0-rc3](https://download.qemu.org/qemu-11.2.0-rc3.tar.xz), which prints `11.1.93`; verify its [release signature](https://www.qemu.org/download/). `virt-11.2`, KVM, VNC and PipeWire must be available. If building only `qemu-system-aarch64`, also build `ninja update-keymaps` in the build directory if VNC reports a missing `en-us` keymap.
2. **Start with the packaged AArch64 EDK2 code and matching VARS template.** The Arch `edk2-aarch64` 202608-1 pair reached the language picker in a disposable `ramfb` guest. A second known-working pair on the persistent VM came from [Debian's `qemu-efi-aarch64` package](https://packages.debian.org/trixie/qemu-efi-aarch64), version `2025.02-8+deb13u1`, `usr/share/AAVMF/AAVMF_CODE.fd` and `AAVMF_VARS.fd`. Extract it into a user directory if needed; do not install it over the host package. These tests used ordinary, non-Secure-Boot guest firmware. Do not downgrade an enrolled VM or discard its NVRAM/TPM.
3. On a **shut-off** VM, set `ramfb = true` in the profile. For a new VM run `./recipe prepare` once. For an existing one, **do not run prepare again**: back up the inactive XML (`virsh -c qemu:///session dumpxml --inactive DOMAIN`) and its private VARS file. Changing the video option alone does not require resetting VARS. Keep the disk, UUID and TPM.
4. Run `./recipe render --install-media > install.xml`, `virsh -c qemu:///session define --validate install.xml`, then `./recipe open`. Press a key **only on the initial optical boot prompt** if shown. Verify the VNC viewer reaches **Windows 11 Setup → Select language settings**; reaching TianoCore alone isn't success. Install to the blank **guest NVMe** disk; do not restart the installer from the ISO after Windows reboots.
5. Keep `ramfb = true` when rendering `domain.xml` without install media, so the display doesn't silently change during first boot. This mode provides a basic framebuffer, **not** the VirtIO GPU, 3D acceleration or automatic guest resizing. Treat switching to VirtIO as a separate, reversible test after installing Windows: shut down, save the known-working XML, disable `ramfb`, render and redefine. Restore the saved definition if the display fails. Reaching interactive Setup was verified; it is not evidence of activation, a working post-install VirtIO display or client connectivity.

### Passing Windows 11 Secure Boot and TPM checks

The language picker does **not** test all Windows 11 requirements. If Setup subsequently rejects the machine, keep the working `ramfb` display and check guest Secure Boot and TPM separately. Do not bypass Setup checks or enable test signing. For a **new** ARM64 guest on this host:

1. Use the signed Fedora 44 AArch64 EDK2 package's `QEMU_EFI.qemuvars.fd`, `vars.secboot.json` and `90-edk2-aarch64-qemuvars-sb-enrolled.json`. The first file is **ROM firmware**, not a flash VARS image. The second is a template containing Microsoft keys and the revocation database. Set `firmware` and `vars_template` to those two files and `protected_uefi_vars = true`. Keep the source templates read-only.
2. If the package was extracted rather than installed, put a copy of its firmware descriptor in `~/.config/qemu/firmware/` and change `mapping.filename` and `mapping.uefi-vars.template` to the absolute extracted paths. Verify `virsh -c qemu:///session domcapabilities --emulatorbin /path/to/qemu-system-aarch64 --machine virt-11.2` reports `<varstore supported='yes'/>` and Secure Boot/enrolled keys are supported. A bare ROM loader without EFI selection isn't sufficient: libvirt rejects it with “ACPI requires UEFI on this architecture”.
3. `prepare` copies the enrolled template to a private writable `vars.json`. The rendered domain uses native libvirt EFI ROM + JSON `varstore`, forces authenticated variable updates and disables custom mode. Its `tpm-tis` device uses swtpm 2.0. On a disposable guest with this combination, Windows PE reported `UEFISecureBootEnabled=1`, loaded Microsoft's TPM driver and recorded measured boot events; the signed installer passed the hardware check. This is guest firmware only: no host firmware or bootloader changes.
4. For automated deployment, attach `Autounattend.xml` **only to a verified empty target**. The answer disc and Windows ISO belong only on the initial boot. Give that boot an `on_reboot` action of `destroy`. Start paused, redefine the inactive domain with the disk-only boot configuration, verify it contains neither Windows nor answer media, then resume. After Windows requests its first restart, start that already-defined domain. If signed drivers or installers are still needed, `keep_support_media = true` preserves only the read-only driver and setup discs. Never boot the answer file again on an installed disk.

**Verified end point:** Windows 11 Pro installed unattended to a fresh 100 GiB NVMe disk and reached the standard “Name your device” first-run screen after booting that disk. The answer file selected Pro from the verified ARM64 image and supplied signed ARM64 NetKVM and vioserial drivers under `$WinPEDriver$`. No product activation, identity, or corporate enrollment was supplied. With driver and setup discs retained, ports 1–4 of the extra XHCI controller are already allocated or reserved; use a separate USB controller for the temporary answer disc rather than assuming a fifth port exists.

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
# For the patched helper, supply its SHA-256 recorded on your build host:
D:\install-display.ps1 -DriverRoot E:\ -ResizeHelper D:\viogpuap.exe -ResizeHelperSHA256 $buildHash
# On an installed, logged-in guest, add -HelperOnly to skip all driver installs.
```

For UTM media, pass `E:\Drivers`. The script stages all three drivers and registers the automatic `vgpusrv` service with the matching helper in the same directory. The display INF installs its kernel driver; that alone does not install the user-mode resize service. Verify `Get-Service vgpusrv` and confirm the resolution changes in Windows itself.

On the dual-display profile, Windows must use the VirtIO desktop, not the firmware framebuffer. Choose **PC screen only** if that selects VirtIO on your guest; verify which screen shows the local Windows desktop rather than relying on the projection label. In a verified dual-head installation the stock helper stopped after adapter 0 even after a service restart. The signed kernel driver stayed in place; the patched user-mode helper in `patches/display/` selected the active adapter. Use the patched installation above for that topology, subject to your organization's application policy. Do not disable signing, Secure Boot or script policy.

Keep the patched ARM64 helper, its license and the exact setup media with your VM recovery inputs; the VirtIO driver ISO alone gives you the stock helper again. Verify a reinstall by selecting **2560×1600** in the tray, then your saved preset: both the guest's resolution and the GPU framebuffer (`tools/fit-vnc-window --current unix:$XDG_RUNTIME_DIR/DOMAIN-gpu.sock`) must follow. To restore the viewer and tray after a host reinstall, run `./recipe install-desktop --profile /path/to/profile.toml` and log in again. The launcher starts the reconnect monitor; no boot-time VM autostart is required.

For a build without the Microsoft SDK, apply `patches/display/virtio-display-resize.patch` to [the pinned driver source](https://github.com/virtio-win/kvm-guest-drivers-windows/tree/47e330f26153619255c3190c6aa8810cd9e7b7fd), then use `patches/display/build-mingw.sh`. Unpack [LLVM-MinGW's UCRT toolchain](https://github.com/mstorsjo/llvm-mingw/releases/tag/20261202) for the **build host**, and place Wine 11.0's [`d3dkmthk.h`](https://github.com/wine-mirror/wine/blob/wine-11.0/include/ddk/d3dkmthk.h) and [`d3dukmdt.h`](https://github.com/wine-mirror/wine/blob/wine-11.0/include/d3dukmdt.h) together in a private include directory. From an empty build directory:

```sh
/path/to/recipe/patches/display/build-mingw.sh /path/to/llvm-mingw /path/to/wine-headers /path/to/patched-virtio-source
sha256sum viogpuap.exe
```

The executable is locally built, not a Microsoft-signed package. Set `$buildHash` in the elevated Windows console to that SHA-256, not a hash read from the guest after copying. `-HelperOnly` checks the installed service against the stock driver media, refuses to overwrite an unknown helper, and retains `viogpuap.exe.stock` in `Program Files\VirtIO Display Resize`. If a service/driver update changes the hashes, review the new package first. To roll back the user-mode change, stop `vgpusrv`, restore that verified `.stock` file as `viogpuap.exe`, and start the service. There is no need to restart Windows or replace the kernel driver.

For host↔VM clipboard, the reference used the VirtIO serial driver, an automatic LocalSystem `vdservice` and its companion patched ARM64 `vdagent.exe`. Use compatible service and agent binaries from your selected guest-tools distribution. The source/build notes are in README. Install both into one directory, register the service through its installer, and check `Get-CimInstance Win32_Service -Filter "Name='vdservice'"` to locate the active binaries before replacing a helper. Test Unicode text in each direction. The reference clipboard fix was verified in the virt-manager console; verify the selected Remmina build separately. Remote Horizon clipboard also depends on client policy. [UTM guest-tools installer source](https://github.com/utmapp/spice-nsis/blob/main/win-guest-tools.nsis)

## Client acceptance

1. In Windows, confirm Ethernet, GPU, camera and audio endpoint status. Apply updates/activation and the client’s required security or device enrollment. Verify a shutdown and cold start, both with the dock connected and unplugged.
2. Install client-provided packages before connecting to a full-tunnel VPN. On the reference guest the installed versions were Cisco VPN and DART 5.1.17.3394, Horizon 8.20.0 and Zoom ARM64 VDI plugin build 27210 with plugin management build 27220. Disk download names can differ from installed versions. Use the client’s current matrix.
3. Verify the **local guest** can record camera motion, play a sound and record the microphone. Verify the tray can open/focus the viewer, resize, select devices and reconnect after a display change. Compare current and saved audio routes, switch with **Apply Audio Now**, and check the guest framebuffer size in **Display**. For a camera attachment change, save the choice, then use **Restart** when it is safe to shut down Windows.
4. Connect Cisco and complete MFA inside Windows. Open Horizon, sign in, start an assigned desktop, and verify Zoom's VDI connection and two-way audio/video during an actual meeting. Verify Linux host routing separately. Guest VPN network policy and session limits still apply.
5. Confirm the guest starts only when requested if that is your preferred workflow. Inspect `virsh -c qemu:///session dominfo DOMAIN` for Autostart and Managed save. The reference user's libvirt also sets `auto_shutdown_restore = 0` in its qemu.conf; that setting affects all domains for the user.

## Optional differences from the workstation

- **Guest management SSH.** The working machine has a loopback port forwarded to Windows OpenSSH with a fixed guest LAN address. It was used for diagnostics and opening Windows Camera settings from Linux. The recipe needs no SSH for installation, media controls or the viewer. Open Windows Settings → Bluetooth & devices → Cameras to preview inside the guest. For SSH, provision separate keys, port and guest address per VM, and follow client rules on management access.
- **Desktop integration.** The recipe exposes a per-profile tray, VM settings via optional virt-manager, host camera preview via ffplay, and graceful restart. The working host also has personalized desktop shortcuts, a TigerVNC fallback, a customized virt-manager clipboard wrapper and desktop-specific key mappings. Those integrations are outside the portable Remmina workflow. Install the per-profile desktop launcher and tray autostart with the README command.
- **Memory save.** The successful reference test saved a VM whose USB webcam frontend was absent, then attached it after restore. A plain save with the frontend attached crashed on subsequent camera access. This recipe's normal launch is a cold boot; disk save with a webcam is a separate maintenance workflow. Never replay an old saved RAM image against a disk that has since advanced.
- **Windows preferences.** The reference user disabled selected visual effects and consumer applications. Those choices and client-specific certificate material are intentionally local.

## What the audit exercised

A separate reduced-memory ARM KVM domain on the reference host reached EDK2 using stock QEMU, a fresh disk and firmware variables. QEMU enumerated the NVMe disk and the two read-only install media. A second run booted an ARM64 EFI application from a synthetic El Torito ISO. A third-media test verified all three USB storage devices can coexist and the VM can start with a missing camera and audio endpoint while preserving its saved device preferences. The M2 Max installation described above subsequently verified a clean Microsoft ARM64 Pro installation through first-run setup; corporate MFA enrollment and a second-client VDI call were not tested.
