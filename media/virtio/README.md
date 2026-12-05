# FaceTime HD via VirtIO on Windows ARM64

This optional camera path was tested on ARM64 Linux with 16 KiB host pages, Windows 11 ARM64, and a FaceTime HD V4L2 device. The Windows device appears as **FaceTime HD via VirtIO (lab)**. Linux captures NV12 at 640×480 and FFmpeg converts each frame to YUY2 at the same dimensions. The guest driver exposes one capture pin. Windows Media Foundation and Zoom's settings preview inside a Horizon desktop both received live video. Call latency, background blur, other webcams, and suspend/resume are outside that verification. The QEMU frontend currently blocks migration with the shared-memory device attached. Use cold boot.

## Linux backend and VM

1. Check that your emulator lists `vhost-user-media-pci` in `-device help` and supports the profile's machine and audio backends. Upstream 11.2.0-rc3 worked in the test guest. The previously installed 11.1.4 package lacked the device. Check capabilities on your own build.
2. Confirm that the FaceTime device offers NV12 at 640×480 and 30 fps using `v4l2-ctl --list-devices` and `v4l2-ctl -d DEVICE --list-formats-ext`. Use a stable device link or resolve the sysfs label at backend startup. A decoder can occupy an earlier webcam device number.
3. Run `media/virtio/build-host /path/to/empty/build` with Rust, Cargo, Git, curl, patch, a C toolchain, and Linux headers. Install the resulting `vhost-device/target/release/vhost-device-media` executable in a user-owned location. Install FFmpeg at `/usr/bin/ffmpeg`. The patch pads the backend allocation to the host page size and starts FFmpeg when Windows opens a stream.
4. In `~/.config/systemd/user/`, create the following two units. These names are for one VM. Give each additional VM its own socket and backend. Replace the executable and capture-device paths with your values.

`work-camera.socket`

```ini
[Socket]
ListenStream=%t/work-camera.sock
SocketMode=0600
RemoveOnStop=yes
[Install]
WantedBy=sockets.target
```

`work-camera.service`

```ini
[Service]
Environment=FACETIME_NODE=/dev/v4l/by-path/YOUR-CAMERA
ExecStart=%h/.local/bin/vhost-device-media --socket-fd 3 --backend simple-capture
```

5. Run `systemctl --user daemon-reload` and `systemctl --user enable --now work-camera.socket`. Set `virtio_camera_socket = "$XDG_RUNTIME_DIR/work-camera.sock"` and `camera = ""` in the profile. The renderer adds shared memfd RAM, the socket chardev, and one PCI camera. Save the current inactive XML before applying the newly rendered definition to a powered-off guest. On an existing customized VM, merge just those camera and memory elements and keep its existing firmware, disk, display, and audio arguments. The socket is ready before QEMU connects and a new backend can start on the next boot.

## Sending BlurCam through the same Windows camera

The optional `blur-producer.py` runs the host BlurCam segmentation model and writes 640×480 YUY2 frames directly to the backend. Windows keeps the same camera name. This path needs no loopback device. Install the bundled BlurCam Python package and its dependencies (including OpenCV with `COLOR_BGR2YUV_YUY2`) and cache its segmentation model with `python -c 'from linuxcam.models import get_model_path; get_model_path()'` using that environment.

Set `VIRTIO_CAMERA_PRODUCER` in the backend service to an executable wrapper that runs the BlurCam environment's Python with the absolute path to `blur-producer.py`. Set `CAMERA_SOURCE_CONFIG` to the absolute path of a JSON file with a `blur_camera` key containing the physical camera's sysfs name, or `off` for black frames. The producer reads blur strength from `~/.config/blurcam/config.json` (for example `{"blur":151,"threshold":0.5}`). A strength of 1 disables blur. Input and blur changes apply during capture. A missing source produces black frames. Backend binary and service changes take effect on the next cold start. To verify, run the guest frame checker and open a guest preview; toggle blur against a detailed background.

## Windows driver

Build in an empty directory on Linux with Python 3, patch, clang-cl and lld-link. Obtain the following Microsoft NuGet packages at version `10.0.26100.6584` and extract each under the kits directory using its lowercase package ID as its subdirectory name.

- Microsoft.Windows.WDK.ARM64
- Microsoft.Windows.SDK.CPP
- Microsoft.Windows.SDK.CPP.ARM64

```sh
git clone https://github.com/microsoft/Windows-driver-samples.git
git -C Windows-driver-samples checkout bc620750290b6bd463a8168ade5e54255ab9cac7
media/virtio/build-driver.py Windows-driver-samples /path/to/kits /path/to/new/output
```

Copy the output's `pkg` directory and `verify-video.exe` to Windows. Use an elevated PowerShell and SDK/WDK developer shell with SignTool and Inf2Cat on PATH. The following setup creates a local test signer. For a managed guest, use a signing and boot policy approved for that environment. Check Secure Boot and BitLocker before changing boot settings. The verified guest had Secure Boot off and a fully decrypted system drive.

```powershell
$cert = New-SelfSignedCertificate -Type CodeSigningCert -Subject 'CN=Work Camera Test' -CertStoreLocation Cert:\LocalMachine\My -KeyExportPolicy NonExportable -HashAlgorithm SHA256
Export-Certificate -Cert $cert -FilePath camera.cer
foreach ($store in 'Root','TrustedPublisher') {
    Import-Certificate -FilePath camera.cer -CertStoreLocation "Cert:\LocalMachine\$store"
}
signtool sign /sm /s My /sha1 $cert.Thumbprint /fd SHA256 pkg\viomedia.sys
Inf2Cat /driver:"$pwd\pkg" /os:10_CO_ARM64
signtool sign /sm /s My /sha1 $cert.Thumbprint /fd SHA256 pkg\viomedia.cat
bcdedit /set '{current}' testsigning on
```

Check that each signing and catalog command succeeded. Restart Windows, then run the following from the same directory. If transferring an already signed package, verify the signer fingerprint through a trusted channel, import only the public certificate into the two test guest stores above, enable test signing and restart before installation. The signing key can stay with the builder.

```powershell
pnputil /add-driver pkg\viomedia.inf /install
Get-PnpDevice -PresentOnly -Class Camera
.\verify-video.exe
```

Expect status OK, native format 32595559 (YUY2), and 75 frame hashes. Compare with the sampled hashes from `journalctl --user -u work-camera.service`. Then open Horizon and select the camera in the remote app. Close the preview and verify Linux releases the capture device. The checker prints hashes by default and does not save pictures.

## Rollback

Shut down Windows, restore the saved inactive XML (or clear the VirtIO socket setting and render your previous camera configuration), and boot the guest. Remove this camera's specific OEM INF using `pnputil /delete-driver oemNN.inf /uninstall` after identifying it with `pnputil /enum-drivers`. If this is the only test driver, set `bcdedit /set '{current}' testsigning off` and reboot. Remove only this test certificate from the guest stores if it no longer signs any needed drivers. Disable the camera socket after all VMs using it have stopped.
