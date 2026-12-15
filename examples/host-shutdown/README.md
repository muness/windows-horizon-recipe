# Shut guests down with the host

A host that powers off with a running Windows guest kills QEMU, and Windows next boots from a disk
that was never shut down cleanly. This service asks every running **session** libvirt guest
(`qemu:///session`) to shut down before the host stops your user manager, and waits for them.

It needs no changes to the recipe or the VM definition and does not start guests at boot.

## Install

From this directory, once:

```sh
sudo install -Dm755 libvirt-session-guests /usr/local/libexec/libvirt-session-guests
sudo install -Dm644 libvirt-session-guests@.service /etc/systemd/system/libvirt-session-guests@.service
sudo systemctl daemon-reload
sudo systemctl enable --now "libvirt-session-guests@$(id -u).service"
systemctl is-active "libvirt-session-guests@$(id -u).service"
```

The unit is a oneshot with `RemainAfterExit`: starting it does nothing, and **stopping it runs the
shutdown**. systemd stops services in reverse order of starting, so `After=user@UID.service` makes it
stop (and run the script) before your user manager, and with it QEMU and its sockets, goes away.

## What it does

- Does nothing if libvirt's session socket doesn't exist, so a boot without guests never starts libvirt.
- For each active guest: resumes it if paused or power-management suspended, then `virsh shutdown`.
- Waits up to 90 seconds in total (the unit allows 105 s) for all guests to turn off, then logs what
  is still active and exits non-zero.
- **Never forces power off.** If a guest ignores the request, the host still shuts down after the
  timeout, and that guest is killed like before.

## Check it

After a normal reboot or shutdown:

```sh
journalctl -b -1 -u "libvirt-session-guests@$(id -u).service"
```

You should see `Requesting guest shutdown: UUID` and `All libvirt session guests are off.`

**Do not stop or restart the service while guests are running** unless you mean to shut them down.
`virsh -c qemu:///session list` shows what is running.

## Things that went wrong

- **A Windows guest ignored `virsh shutdown`** for minutes on the reference machine, while shutting
  down from inside Windows worked. Probable cause: Windows' power-button action was not "Shut down" (the
  guest logged no shutdown event). Run
  [`examples/guest-management/guest-power-button.ps1`](../guest-management/guest-power-button.ps1) in the
  guest once; the setting lives in the power scheme and survived a reboot. After it, the same request
  shut the guest off in about ten seconds. This service sends exactly that request, so it needs this
  fix in the guest. Test `virsh -c qemu:///session shutdown DOMAIN` before relying on the service.
- Afterwards `virsh` once failed with "Function not implemented" on lock and token files. Stopping the
  session's `virtqemud` with no guests running, and letting it respawn, fixed it. The cause was not
  found.
- Another user's guests need their own instance: `libvirt-session-guests@UID.service`.
