# Audio and camera setup

Follow the signal through three places: the Linux host, the local Windows workstation, and the remote Horizon desktop. Test each before opening Zoom. The local Windows VM owns the client VPN and the media devices.

## Speakers and microphone

1. Start PipeWire and WirePlumber in the same Linux user session as libvirt. Run `wpctl status -n` and find the output under **Sinks** and microphone under **Sources**. Use `wpctl inspect ID` to get each exact `node.name`. A sink monitor captures computer playback; select a physical or processed microphone source for calls.
2. For the host defaults, leave `input` and `output` empty in the client profile. For a specific dock, set `input` to its mic source name and `output` to its speaker sink name. Re-render and redefine the powered-off domain as described in the main guide. The PipeWire backend feeds **Intel HDA duplex**. Windows sees **Speakers (High Definition Audio Device)** and **Line In (High Definition Audio Device)**.
3. In local Windows **Settings → System → Sound**, select those devices. Play the speaker test and speak into the input test or make a short Sound Recorder recording and play it back. Enable microphone access for desktop apps in Windows privacy settings. To diagnose silence, watch the QEMU playback and recording streams in Linux `pavucontrol` while the guest test runs. Check the device, mute and volume on each side.
4. To switch docks during a session, open **Camera, sound and display → Audio**. Compare the **Current** and **Saved** rows for the microphone and speakers. Select the endpoints, then click **Apply Audio Now**. The button enables when it can identify the guest streams and a selected route differs. If a stream is missing, start the guest recording or playback test and refresh the panel. **Host default** resolves to the current host device when applied. Use **Save device choices for next start** to keep the selection. For independent manual routing, the **Recording** and **Playback** tabs in `pavucontrol` show the streams while in use.
5. In Horizon, allow microphone/webcam access if prompted. In the remote desktop, test Windows audio first, then select the redirected speaker and microphone in the meeting app. Reopen the app if it retained an old endpoint. In a Zoom meeting, check **Statistics → VDI** for plugin connection before attributing lag to host audio.

**Verify the next start, not just the current stream.** The panel saves the endpoint names in the inactive libvirt definition and `tray-media.json` in the VM directory. Back up that file with the private profile; set `output` in the profile for fresh installations. In `virsh -c qemu:///session dumpxml --inactive DOMAIN`, the `pipewire,id=winaudio` argument should include `out.name=` with the intended sink name. The launcher uses the host default for that boot if the selected device is unplugged, without erasing the saved choice. Reconnecting the dock mid-session is not a cold start: check **Current**, and use **Apply Audio Now** if needed.

### Clicks in speaker playback during calls

Watch `pw-top` during audible clicks. Compare the **change** in ERR on QEMU's playback stream and on the physical sink over the same interval. Use `pactl list sink-inputs` to identify playback if QEMU has two similarly named streams. Rising QEMU errors alongside a steady sink counter warrant checking the host scheduler before increasing audio latency.

1. With the guest running, use `ps -eLo pid,tid,cls,rtprio,comm | grep '[d]ata-loop'`. Match the PID to the guest's QEMU process. On Linux, `TS` means ordinary time sharing. `RR` or `FF` with a numeric priority indicates real-time scheduling. Check the PipeWire server's data thread as well.
2. Check `grep 'Max realtime priority' /proc/PID/limits` for the QEMU process, replacing PID with its number. Check the host session log with `journalctl --user -b -g 'RTKit|mod.rt'`. A zero limit prevents the client from granting itself real-time priority. PipeWire can request priority through the realtime portal or RTKit. If the journal reports RTKit **ServiceUnknown**, check whether the system bus offers it with `busctl --system --activatable list | grep org.freedesktop.RealtimeKit1`. [PipeWire real-time module documentation](https://man.archlinux.org/man/extra/libpipewire/libpipewire-module-rt.7.en)
3. If the host lacks this provider and uses the default PipeWire RT module, install the distribution's **rtkit** package during setup. On Arch Linux ARM the install command is `pkexec /usr/bin/pacman -S --needed rtkit`. A new PipeWire client can then request scheduling through D-Bus. Check the actual scheduling class after the next normal guest start and fresh PipeWire session. Package installation alone does not verify that an existing thread acquired priority.
4. Compare playback ERR deltas and audible clicks on a comparable call, with the same volume, routes and buffer settings. An improved counter and clean playback together are the acceptance check.

### Keep direct RTKit scheduling across VM starts

On the reference host, the default portal path gave QEMU’s audio thread round-robin priority 1 with a zero real-time CPU limit. Two boots ended shortly afterward. Selecting RTKit directly gave the thread round-robin priority 20 with a 200,000 µs limit, and Windows reached the desktop. A 15-second Windows playback test recorded zero new QEMU or sink errors. Use the following setup to reproduce that configuration per VM.

On Omarchy, first check whether `omarchy-settings` already supplies `/etc/pipewire/client.conf.d/50-omarchy-rtkit.conf` with `rtportal.enabled = false`. If it does, check the running VM before adding any override: `journalctl -b -u rtkit-daemon` should show the actual QEMU audio thread granted real-time priority. Confirm its scheduling class and timeout as in step 3 below. When these match, no per-VM copy of the client configuration is needed.

1. After preparing the VM directory, copy the host’s stock `/usr/share/pipewire/client.conf` into that directory as `pipewire-rtkit-client.conf`. In the existing `libpipewire-module-rt` module’s `args` block, enable these three settings. Keep the remainder of the client configuration, including the native protocol module.

   ```text
   rtportal.enabled = false
   rt.time.soft = 200000
   rt.time.hard = 200000
   ```

2. Set `pipewire_client_config = "~/VMs/client-a-work/pipewire-rtkit-client.conf"` in the client profile, using your VM’s directory. Render and define the VM as usual. The recipe includes the absolute path as QEMU’s `PIPEWIRE_CONFIG_NAME` in both installation and runtime XML. Keep the file with the VM and include it in backups.
3. Verify persistence with `virsh -c qemu:///session dumpxml --inactive DOMAIN`. After a cold start, check the running XML for the same path. Match the QEMU audio thread’s PID in `ps -eLo pid,tid,cls,rtprio,comm` and check `grep 'Max realtime timeout' /proc/PID/limits`. The reference host reported `RR 20` and `200000 200000 us`. Also check the desktop and audio under normal load. RTKit policy and limits may differ on other hosts.

## Camera without effects

Install `v4l-utils`. Run `v4l2-ctl --list-devices`, then `v4l2-ctl -d DEVICE --all` and `v4l2-ctl -d DEVICE --list-formats-ext`. Choose the capture interface. A single webcam may also expose metadata interfaces. Test with `ffplay -f v4l2 -i DEVICE` on Linux and close that preview afterward. Use a stable capture symlink under `/dev/v4l/by-id/` when available. The physical device must offer a mode the patched QEMU backend accepts. The BlurCam route below supplies a known guest-compatible format when raw capture fails.

Set the recipe profile’s `emulator` and `camera` as described in the main README. A domain hardware change takes effect on a cold start. Keep the emulated USB webcam on port 2 and auxiliary storage on other ports. The reference Windows installation previously associated a storage driver with a reused camera port.

## BlurCam with live camera switching

Use the patched QEMU build from the main README. On the Linux host install a **v4l2loopback module matching the running kernel**, `v4l-utils`, `udevadm`, Python 3.12 and uv. Commands below run from the recipe root, on a fresh setup. The Python source under `media/blurcam` is the reference worker, including its MIT license. The NV12 adapter keeps a stable virtual camera and preserves the input aspect ratio.

1. Pick an unused video number. These examples assume 10. Check `v4l2-ctl --list-devices` first. If the module is unloaded, load it with `pkexec /usr/bin/modprobe v4l2loopback video_nr=10 card_label=BlurCam exclusive_caps=1` (adjust the absolute modprobe path on your distribution). If already loaded, use an existing BlurCam device or add a free device with `v4l2loopback-ctl add -n BlurCam -x 1 /dev/video10` using local elevation. Verify `cat /sys/class/video4linux/video10/name` prints `BlurCam`. For persistence on a fresh host, place `options v4l2loopback video_nr=10 card_label=BlurCam exclusive_caps=1` in `/etc/modprobe.d/blurcam.conf` and `v4l2loopback` in `/etc/modules-load.d/blurcam.conf`. Merge existing module options if other virtual cameras are configured.
2. Install the worker and prefetch its segmentation model while online:

   ```sh
   envdir="$HOME/.local/share/horizon-blurcam/venv"
   uv venv --python 3.12 "$envdir"
   uv pip install --python "$envdir/bin/python" -c media/requirements-tested.txt ./media/blurcam
   "$envdir/bin/python" media/blurcam-nv12.py --download-model
   ```

3. List physical source names with `grep -H . /sys/class/video4linux/video*/name`. Use the exact capture-device label, for example `apple-isp` for the reference FaceTime camera. From a fresh config:

   ```sh
   mkdir -p ~/.config/blurcam
   printf '%s\n' 'apple-isp' > ~/.config/blurcam/source
   printf '%s\n' '{"blur":1,"threshold":0.5,"width":640,"height":360,"fps":30,"output":"/dev/video10"}' > ~/.config/blurcam/config.json
   "$envdir/bin/python" media/blurcam-nv12.py
   ```

   Wait for **Virtual camera ready**. From another terminal check `v4l2-ctl -d /dev/video10 --get-fmt-video` for NV12. Open `ffplay -f v4l2 -i /dev/video10`, check real moving frames, then close the preview. In the client profile set `camera = "/dev/video10"`. Have one producer own that loopback device.

4. For automatic startup, stop the foreground worker with Ctrl+C. Install the adapter at the location used by this user service:

   ```sh
   install -Dm644 media/blurcam-nv12.py ~/.local/share/horizon-blurcam/blurcam-nv12.py
   install -Dm644 media/horizon-blurcam.service ~/.config/systemd/user/horizon-blurcam.service
   systemctl --user daemon-reload
   systemctl --user enable --now horizon-blurcam.service
   journalctl --user -u horizon-blurcam.service -n 20
   ```

5. **While Windows is running:** switch cameras by replacing the single line in `~/.config/blurcam/source` with the other physical label, e.g. `Logitech BRIO`. Use `off` for black video. Toggle strong blur with `~/.local/share/horizon-blurcam/venv/bin/blurcam config --blur 151`, or use `--blur 1` for visually unblurred video. For BRIO hardware zoom, inspect `v4l2-ctl -d PHYSICAL_DEVICE --list-ctrls` and set a supported value, e.g. `v4l2-ctl -d PHYSICAL_DEVICE -c zoom_absolute=100`. Input, zoom and blur update live behind the same guest camera. Changing output dimensions or FPS requires restarting the worker and reopening the preview.

## Verify the remote path

Open **Settings → Bluetooth & devices → Cameras** in the local Windows VM and select **Integrated Camera**. Check motion with a lit subject. Then open the remote Horizon desktop and test its redirected camera, followed by the meeting app’s own preview. If Windows lists the camera but shows black, first confirm the loopback label, active producer, selected physical source and moving Linux preview. A camera activity light alone does not establish usable video. After disk restore, follow the camera hot-attachment procedure described in the main README. The reference build crashed on use of a webcam carried through restore.
