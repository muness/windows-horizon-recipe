"""Offline checks of start-domain's one-boot VPN NIC and SSH forward; no libvirt or guest needed."""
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


class VpnNic(unittest.TestCase):
    def setUp(self):
        self.socket = Path(self.enterContext(tempfile.TemporaryDirectory())) / "vpn.sock"
        self.socket.touch()

    def args(self, root):
        return [a.get("value") for a in root.findall(f"./{sd.Q}commandline/{sd.Q}arg")]

    def test_second_nic_gets_its_own_root_port_and_leaves_the_first_alone(self):
        root = definition()
        before = ET.tostring(root.find("devices/interface"))
        changed, note = sd.vpn_nic(root, {"vpn_socket": str(self.socket)})
        self.assertTrue(changed)
        self.assertIn("52:54:00:b8:ea:19", note)
        self.assertEqual(ET.tostring(root.find("devices/interface")), before)
        added = root.findall("devices/controller")[-1]
        self.assertEqual((added.get("index"), added.find("target").get("chassis"), added.find("target").get("port"),
                          added.find("address").get("function")), ("4", "4", "0xb", "0x3"))
        flag, netdev, flag2, nic = self.args(root)
        self.assertEqual((flag, flag2), ("-netdev", "-device"))
        self.assertEqual(json.loads(netdev), {"type": "stream", "id": "vpnnet", "server": False, "reconnect-ms": 1000,
                                              "addr": {"type": "unix", "path": str(self.socket)}})
        self.assertEqual(json.loads(nic), {"driver": "virtio-net-pci", "netdev": "vpnnet",
                                           "mac": "52:54:00:b8:ea:19", "bus": "pci.4", "addr": "0x0"})

    def test_missing_socket_changes_nothing_and_says_so(self):
        root = definition()
        before = ET.tostring(root)
        changed, note = sd.vpn_nic(root, {"vpn_socket": str(self.socket) + ".gone"})
        self.assertFalse(changed)
        self.assertIn("not attached", note)
        self.assertEqual(ET.tostring(root), before)

    def test_no_profile_setting_is_a_no_op(self):
        root = definition()
        self.assertEqual(sd.vpn_nic(root, {}), (False, None))

    def test_mac_wraps_instead_of_overflowing(self):
        self.assertEqual(sd.next_mac("52:54:00:b8:ea:ff"), "52:54:00:b8:ea:00")

    def test_refuses_a_definition_with_more_than_one_nic(self):
        with self.assertRaisesRegex(ValueError, "exactly one"):
            sd.vpn_nic(definition(nics=2), {"vpn_socket": str(self.socket)})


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
