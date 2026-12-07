"""Offline tests for diagnostics. No host audio, camera, libvirt or GTK display needed."""
import os
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

TOOLS = Path(__file__).resolve().parents[1] / "tools"
with patch.object(sys, "path", [str(TOOLS), *sys.path]):
    import workstation_diagnostics as diag

ID = "633f2962-e958-4493-b05d-1ee6a690490e"


def domain(*args, active=False, identity=ID):
    root = ET.fromstring(f'<domain><uuid>{identity}</uuid><name>unit</name>'
                         '<devices><input type="keyboard" bus="usb"><address port="2"/></input>'
                         '<video><model type="virtio"/></video></devices></domain>')
    if active:
        root.set("id", "4")
    cmd = ET.SubElement(root, diag.Q + "commandline")
    for arg in args:
        ET.SubElement(cmd, diag.Q + "arg", value=arg)
    return root


class DiagnosticFacts(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.folder / "domain.uuid").write_text(ID)
        self.config = dict(directory=str(self.folder), domain="unit")
        for helper, result in (("host_keyboard", "test keyboard"), ("blurcam", "test BlurCam"), ("video_names", {})):
            self.enterContext(patch.object(diag, helper, return_value=result))

    def test_stopped_checks_host_endpoints_but_never_looks_for_guest_clients(self):
        root = domain("-audiodev", "pipewire,id=winaudio,in.name=usb-dock")
        endpoints = {"input": ({"internal": "Internal microphone"}, "internal", None, None),
                     "output": ({"sink": "USB speakers"}, "sink", None, None)}
        with patch.object(diag, "virsh", return_value=ET.tostring(root)), \
                patch.object(diag, "query", side_effect=["active\n\nactive", "inactive"]), \
                patch.object(diag, "routes", return_value=endpoints) as routes, \
                patch.object(diag, "vm_pid", side_effect=AssertionError), \
                patch.object(diag, "viewer_links", side_effect=AssertionError):
            text = diag.snapshot(self.config)
        routes.assert_called_once_with(ID, live=False)
        for fact in ["Microphone: VM stopped", "usb-dock (device not listed)", "host default: Internal microphone",
                     "Guest input (saved): USB keyboard (port 2)", "Guest camera: VM stopped (not attached)"]:
            self.assertIn(fact, text)

    def test_dormant_audio_server_not_activated_to_collect_status(self):
        with patch.object(diag, "query", return_value="active\n\ninactive"), \
                patch.object(diag, "routes", side_effect=AssertionError):
            rows = diag.audio_status(ID, "running", [])
        self.assertIn("audio server unavailable", rows[0])

    def test_live_route_differs_from_both_saved_device_and_host_default(self):
        saved = list(diag.arguments(domain("-audiodev", "pipewire,id=winaudio,out.name=dock")))
        outputs = {"dock": "USB dock", "hdmi": "Monitor", "speakers": "Internal speakers"}
        with patch.object(diag, "query", return_value="active\nactive"), \
                patch.object(diag, "routes", return_value={"output": (outputs, "speakers", {"index": 0}, "hdmi")}):
            result = diag.audio_status(ID, "running", saved)[1]
        self.assertIn("Speakers: Monitor\n", result)
        self.assertIn("Saved: USB dock · host default: Internal speakers", result)

    def test_reused_name_does_not_probe_the_wrong_guest(self):
        other = domain(active=True, identity="1df1e882-4e27-4db3-9eb1-44e696e80631")
        with patch.object(diag, "virsh", return_value=ET.tostring(other)), \
                patch.object(diag, "vm_pid", side_effect=AssertionError), \
                patch.object(diag, "routes", side_effect=AssertionError):
            text = diag.snapshot(self.config)
        self.assertIn("identity mismatch", text)
        self.assertNotIn("USB keyboard (port 2)", text)

    def test_backend_is_not_attached_without_matching_frontend(self):
        args = list(diag.arguments(domain("-videodev", "v4l2,id=cam,device=/dev/v4l/by-id/Dock,,_Cam")))
        self.assertEqual(diag.camera(args), (None, None))
        args.append(("-device", "usb-video", {"videodev": "cam"}))
        self.assertEqual(diag.camera(args), ("usb-video", "/dev/v4l/by-id/Dock,_Cam"))

    def test_device_present_does_not_mean_guest_has_it_open(self):
        node = self.folder / "video4"
        node.touch()
        alias = self.folder / "camera"
        alias.symlink_to(node)
        spec = "usb-video", str(alias)
        names = {str(node): "Dock camera"}
        self.assertIn("not open by QEMU", diag.camera_text(spec, names, set(), live=True))
        self.assertIn("open by QEMU", diag.camera_text(spec, names, {str(node)}, live=True))
        node.unlink()
        self.assertIn("device missing", diag.camera_text(spec, names, {str(node)}, live=True))

    def test_blurcam_output_alone_is_not_an_open_physical_source(self):
        names = {"/dev/video10": "BlurCam", "/dev/video1": "Front camera"}
        self.assertEqual(diag.observed_source({"/dev/video10"}, names), "no physical camera open")
        self.assertEqual(diag.observed_source(set(names), names), "Front camera (/dev/video1)")
        self.assertNotEqual(diag.observed_source(None, names), "no physical camera open")

    def test_counts_only_connected_server_sockets_for_the_configured_viewer(self):
        endpoint = str(self.folder / "viewer.sock")
        listener = self.enterContext(socket.socket(socket.AF_UNIX))
        listener.bind(endpoint)
        listener.listen()
        root = domain("-vnc", f"unix:{endpoint},id=gpuvnc", active=True)
        args = list(diag.arguments(root))
        def links():
            return diag.viewer_links(root, args, os.getpid(), diag.fd_targets(os.getpid()))
        self.assertIn("0 VNC connections", links())
        client = self.enterContext(socket.socket(socket.AF_UNIX))
        client.connect(endpoint)
        accepted, _ = listener.accept()
        self.enterContext(accepted)
        self.assertIn("1 VNC connection (not evidence of typing)", links())
        accepted.close()
        self.assertIn("0 VNC connections", links())

    def test_mixed_scheduler_policies_not_reported_as_all_realtime(self):
        tasks = self.folder / "777/task"
        for tid, comm in [(1, "data-loop.0"), (2, "data-loop.1"), (3, "CPU 0/KVM")]:
            path = tasks / str(tid)
            path.mkdir(parents=True)
            (path / "comm").write_text(comm)
        with patch.object(diag, "Path", return_value=self.folder), \
                patch.object(os, "sched_getscheduler", side_effect=lambda t: {1: os.SCHED_RR, 2: os.SCHED_OTHER}[t]), \
                patch.object(os, "sched_getparam", return_value=os.sched_param(20)):
            result = diag.scheduling(777)
        self.assertIn("RR 20", result)
        self.assertIn("not RR/FIFO", result)

    def test_guest_shutdown_during_collection_invalidates_live_results(self):
        active = domain("-device", "usb-kbd,port=3", active=True)
        def virsh(cmd, *args):
            return {"dumpxml": ET.tostring(active), "domstate": "running", "domid": "-"}[cmd]
        with patch.object(diag, "virsh", side_effect=virsh), patch.object(diag, "vm_pid", return_value=None), \
                patch.object(diag, "query", return_value="inactive"):
            result = diag.snapshot(self.config)
        self.assertIn("changed during refresh", result)
        self.assertNotIn("usb-kbd", result)


if __name__ == "__main__":
    unittest.main()
