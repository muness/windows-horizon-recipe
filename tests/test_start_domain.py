"""Offline checks of start-domain's one-boot NICs and SSH forward; no libvirt or guest needed."""
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

TOOL = Path(__file__).resolve().parents[1] / "tools" / "start-domain"
loader = importlib.machinery.SourceFileLoader("start_domain", str(TOOL))
spec = importlib.util.spec_from_loader("start_domain", loader)
sd = importlib.util.module_from_spec(spec)
loader.exec_module(sd)

PORT = """<controller type='pci' index='{i}' model='pcie-root-port'><model name='pcie-root-port'/>
<target chassis='{i}' port='0x{p:x}'/>
<address type='pci' domain='0x0000' bus='0x00' slot='0x01' function='0x{f}'/></controller>"""


def definition(mac="52:54:00:b8:ea:18", nics=1):
    ports = "".join(PORT.format(i=i, p=7 + i, f=i - 1) for i in (1, 2, 3))
    nic = (f"<interface type='user'><mac address='{mac}'/><model type='virtio'/>"
           "<address type='pci' domain='0x0000' bus='0x01' slot='0x00' function='0x0'/></interface>")
    return ET.fromstring(
        "<domain xmlns:qemu='http://libvirt.org/schemas/domain/qemu/1.0'><devices>"
        f"<controller type='pci' index='0' model='pcie-root'/>{ports}{nic * nics}</devices>"
        "<qemu:commandline/></domain>")


class VpnNics(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.socket = self.dir / "vpn.sock"
        self.socket.touch()

    def cfg(self, *sockets):
        return {"vpn": [{"name": name, "socket": str(path)} for name, path in sockets]}

    def args(self, root):
        return [a.get("value") for a in root.findall(f"./{sd.Q}commandline/{sd.Q}arg")]

    def test_nic_gets_its_own_root_port_and_leaves_the_first_alone(self):
        root = definition()
        before = ET.tostring(root.find("devices/interface"))
        changed, notes = sd.vpn_nics(root, self.cfg(("Work", self.socket)))
        self.assertTrue(changed)
        self.assertIn("Work NIC 52:54:00:b8:ea:19", notes[0])
        self.assertEqual(ET.tostring(root.find("devices/interface")), before)
        added = root.findall("devices/controller")[-1]
        self.assertEqual((added.get("index"), added.find("target").get("chassis"), added.find("target").get("port"),
                          added.find("address").get("function")), ("4", "4", "0xb", "0x3"))
        flag, netdev, flag2, nic = self.args(root)
        self.assertEqual((flag, flag2), ("-netdev", "-device"))
        self.assertEqual(json.loads(netdev), {"type": "stream", "id": "vpnnet0", "server": False, "reconnect-ms": 1000,
                                              "addr": {"type": "unix", "path": str(self.socket)}})
        self.assertEqual(json.loads(nic), {"driver": "virtio-net-pci", "netdev": "vpnnet0",
                                           "mac": "52:54:00:b8:ea:19", "bus": "pci.4", "addr": "0x0"})

    def test_two_vpns_get_separate_ports_macs_and_netdevs(self):
        second = self.dir / "other.sock"
        second.touch()
        root = definition()
        changed, notes = sd.vpn_nics(root, self.cfg(("A", self.socket), ("B", second)))
        self.assertTrue(changed)
        self.assertEqual(len(notes), 2)
        ports = root.findall("devices/controller")[-2:]
        self.assertEqual([(p.get("index"), p.find("address").get("function")) for p in ports], [("4", "0x3"), ("5", "0x4")])
        devices = [json.loads(a) for a in self.args(root)[1::2]]
        self.assertEqual([d["id"] for d in devices[::2]], ["vpnnet0", "vpnnet1"])
        self.assertEqual([(d["mac"], d["bus"]) for d in devices[1::2]],
                         [("52:54:00:b8:ea:19", "pci.4"), ("52:54:00:b8:ea:1a", "pci.5")])

    def test_missing_socket_changes_nothing_and_says_so(self):
        root = definition()
        before = ET.tostring(root)
        changed, notes = sd.vpn_nics(root, self.cfg(("Work", self.dir / "gone")))
        self.assertFalse(changed)
        self.assertIn("Work NIC not attached", notes[0])
        self.assertEqual(ET.tostring(root), before)

    def test_skipped_vpn_keeps_its_mac_so_the_next_one_is_stable(self):
        root = definition()
        changed, _ = sd.vpn_nics(root, self.cfg(("A", self.dir / "gone"), ("B", self.socket)))
        self.assertTrue(changed)
        self.assertEqual(json.loads(self.args(root)[3])["mac"], "52:54:00:b8:ea:1a")

    def test_no_profile_setting_is_a_no_op(self):
        root = definition()
        self.assertEqual(sd.vpn_nics(root, {}), (False, []))
        self.assertEqual(sd.vpn_nics(root, {"vpn": [{"name": "Actions only"}]}), (False, []))

    def test_mac_wraps_instead_of_overflowing(self):
        self.assertEqual(sd.next_mac("52:54:00:b8:ea:ff"), "52:54:00:b8:ea:00")

    def test_refuses_a_definition_with_more_than_one_nic(self):
        with self.assertRaisesRegex(ValueError, "exactly one"):
            sd.vpn_nics(definition(nics=2), self.cfg(("Work", self.socket)))


class PasstNic(unittest.TestCase):
    def test_nic_moves_to_the_socket_and_keeps_its_mac_and_slot(self):
        root = definition()
        sd.passt_nic(root, "/run/user/1000/demo-net.sock")
        self.assertIsNone(root.find("devices/interface"))
        flag, netdev, flag2, nic = [a.get("value") for a in root.findall(f"./{sd.Q}commandline/{sd.Q}arg")]
        self.assertEqual((flag, flag2), ("-netdev", "-device"))
        self.assertEqual(json.loads(netdev)["addr"], {"type": "unix", "path": "/run/user/1000/demo-net.sock"})
        self.assertEqual(json.loads(nic), {"driver": "virtio-net-pci", "netdev": json.loads(netdev)["id"],
                                           "mac": "52:54:00:b8:ea:18", "bus": "pci.1", "addr": "0x0"})

    def test_ssh_is_forwarded_from_loopback_only_and_only_when_asked(self):
        self.assertEqual(sd.passt_command("passt", 2222)[-2:], ["--tcp-ports", "127.0.0.1/2222:22"])
        self.assertNotIn("--tcp-ports", sd.passt_command("passt", None))

    def test_a_vpn_nic_added_first_keeps_its_own_mac_and_port(self):
        with tempfile.TemporaryDirectory() as directory:
            socket = Path(directory) / "vpn.sock"
            socket.touch()
            root = definition()
            sd.vpn_nics(root, {"vpn": [{"name": "Work", "socket": str(socket)}]})
            sd.passt_nic(root, "/run/user/1000/demo-net.sock")
        devices = [json.loads(a.get("value")) for a in root.findall(f"./{sd.Q}commandline/{sd.Q}arg")[3::4]]
        self.assertEqual([(d["mac"], d["bus"]) for d in devices],
                         [("52:54:00:b8:ea:19", "pci.4"), ("52:54:00:b8:ea:18", "pci.1")])


class SshForward(unittest.TestCase):
    def test_forward_is_loopback_only_to_guest_port_22(self):
        with patch.object(sd.subprocess, "run") as run:
            run.return_value.returncode, run.return_value.stdout, run.return_value.stderr = 0, "", ""
            sd.forward_ssh("demo", {"management_ssh_port": 2222})
        self.assertEqual(run.call_args.args[0][-1], "hostfwd_add hostnet0 tcp:127.0.0.1:2222-:22")

    def test_unset_or_privileged_port_runs_nothing(self):
        with patch.object(sd.subprocess, "run") as run:
            sd.forward_ssh("demo", {})
            sd.forward_ssh("demo", {"management_ssh_port": 22})
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
