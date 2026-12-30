"""Offline domain/XML and sparse storage checks; no hypervisor or live devices."""
import hashlib
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET

TOOL = Path(__file__).resolve().parents[1] / 'tools' / 'fleet-windows'
loader = importlib.machinery.SourceFileLoader('fleet_windows', str(TOOL))
fw = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(fw)

WORKSPACE = 'alice:dev'
TOKEN = hashlib.sha256(WORKSPACE.encode()).hexdigest()
REMOTE = 'fleet.' + TOKEN[:32]
LABEL = 'BlurCam.' + TOKEN[:16]
CAMERA = f'''Driver Info:
    Driver name : v4l2 loopback
    Card type   : {LABEL}
Format Video Capture:
    Width/Height : 640/360
    Pixel Format : 'NV12' (Y/CbCr)
    [0]: 'NV12' (Y/CbCr)
        Size: Discrete 640x360
            Interval: Discrete 0.067s (15.000 fps)
'''
INSTALLER = 'Path = efi/boot/bootx64.efi\nPath = sources/install.wim\n'
WINDOWS = '<operatingsystems><operatingsystem><name>windows</name><arch>x86_64</arch></operatingsystem></operatingsystems>'


def node(kind, name):
    return {'type': 'PipeWire:Interface:Node', 'info': {'props': {
        'media.class': 'Audio/' + kind, 'node.name': name, 'node.virtual': True}}}


class FleetWindows(unittest.TestCase):
    def setUp(self):
        self.pool = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, PIPEWIRE_RUNTIME_DIR=str(self.pool)))
        self.iso = self.pool / 'Windows & setup.iso'
        self.iso.write_bytes(b'trusted installer')
        self.define = SimpleNamespace(domain='work', pool=str(self.pool), workspace=WORKSPACE,
                                      emulator=None, base_x64=None, iso_x64=str(self.iso), displays=1, empty=False,
                                      sha256=hashlib.sha256(self.iso.read_bytes()).hexdigest())
        self.start = SimpleNamespace(domain='work', workspace=WORKSPACE, install=False,
                                     iso_x64=None, sha256=None, tools_iso=None, tools_sha256=None,
                                     audio=False, blurcam=None, rdev=None, occ=False, check_only=False)
        self.conn = Mock()
        self.conn.listAllDomains.return_value = []
        caps = ET.Element('domainCapabilities')
        ET.SubElement(caps, 'path').text = str(self.iso)
        self.conn.getDomainCapabilities.return_value = ET.tostring(caps)
        self.root = fw.definition('work', WORKSPACE, self.iso, self.pool / 'work.qcow2',
                                  self.iso, self.define.sha256)
        self.nodes = [node('Source', REMOTE + '.mic'), node('Sink', REMOTE + '.speaker')]

    def validate(self, root):
        if shutil.which('virt-xml-validate'):
            xml = self.pool / 'domain.xml'
            ET.ElementTree(root).write(xml)
            subprocess.run(['virt-xml-validate', str(xml), 'domain'], check=True)

    def test_delegation_and_architecture_checked_before_libvirt(self):
        for owner, host in [('other', 'x86_64'), ('worker', 'aarch64')]:
            with self.subTest(owner=owner, host=host), patch.object(sys, 'argv', [
                    str(TOOL), '--owner', owner, '--workspace', WORKSPACE, 'work', 'define',
                    '--pool', str(self.pool), '--iso-x64', str(self.iso)]), \
                    patch.object(fw.pwd, 'getpwuid', return_value=SimpleNamespace(pw_name='worker')), \
                    patch.object(os, 'uname', return_value=SimpleNamespace(machine=host)), \
                    patch.object(os, 'access', return_value=True), patch('sys.stderr'), \
                    patch.dict(sys.modules, libvirt=Mock()) as modules:
                with self.assertRaises(SystemExit):
                    fw.main()
                modules['libvirt'].open.assert_not_called()

    @unittest.skipUnless(shutil.which('qemu-img'), 'requires qemu-img')
    def test_iso_defines_off_then_rechecks_and_mounts_read_only_once(self):
        with patch.object(fw, 'output', side_effect=['none\ndbus\n', INSTALLER]):
            fw.define(self.conn, 1, self.define)
        self.conn.createXML.assert_not_called()
        xml, flags = self.conn.defineXMLFlags.call_args.args
        root = ET.fromstring(xml)
        self.validate(root)
        self.assertEqual(flags, 1)
        self.assertEqual(root.find('os/type').get('arch'), 'x86_64')
        self.assertEqual(root.find('os').get('firmware'), 'efi')
        self.assertEqual(root.find('devices/tpm/backend').get('version'), '2.0')
        self.assertEqual([g.attrib for g in root.findall('devices/graphics')], [{'type': 'dbus', 'p2p': 'yes'}])
        self.assertEqual(root.find('devices/video/model').get('type'), 'virtio')
        self.assertTrue(root.find('devices/video/alias').get('name'))
        self.assertEqual(root.find('devices/audio').get('type'), 'none')
        self.assertEqual(self.argv(root), ['-machine', 'i8042=off'])
        self.assertEqual({e.tag: e.get('enabled') for e in root.find('pm')},
                         {'suspend-to-mem': 'no', 'suspend-to-disk': 'no'})
        self.assertEqual({e.get('type'): e.find('address').get('port') for e in root.findall('devices/input')},
                         {'tablet': '1', 'keyboard': '3'})
        self.assertIsNone(root.find("devices/disk[@device='cdrom']"))
        disk = root.find('devices/disk/source').get('file')
        self.assertEqual(json.loads(fw.output('qemu-img', 'info', '--output=json', disk))['virtual-size'], 96 << 30)
        self.start.install = True
        with patch.object(fw, 'output', return_value=INSTALLER):
            fw.boot_devices(root, self.start)
        self.validate(root)
        cd = root.find("devices/disk[@device='cdrom']")
        self.assertEqual(cd.find('source').get('file'), str(self.iso))
        self.assertIsNotNone(cd.find('readonly'))
        self.iso.write_bytes(b'swapped')
        with self.assertRaisesRegex(ValueError, 'mismatch'):
            fw.boot_devices(ET.fromstring(xml), self.start)

    @unittest.skipUnless(shutil.which('qemu-img'), 'requires qemu-img')
    def test_empty_dual_display_firmware_then_manual_install_and_tools(self):
        self.define.iso_x64 = self.define.sha256 = None
        self.define.displays = 2
        self.define.empty = True
        with patch.object(fw, 'output', return_value='dbus'):
            fw.define(self.conn, 1, self.define)
        xml, _ = self.conn.defineXMLFlags.call_args.args
        root = ET.fromstring(xml)
        self.validate(root)
        fw.boot_devices(root, self.start)
        self.assertIsNone(root.find("devices/disk[@device='cdrom']"))
        self.assertEqual([(v.find('alias').get('name'), v.find('model').get('type'),
                           v.find('model').get('heads'), v.find('model').get('primary'))
                          for v in root.findall('devices/video')],
                         [('ua-screenferry', 'virtio', '1', 'yes'), ('ua-screenferry-aux', 'virtio', '1', None)])
        self.assertEqual({e.get('name') for e in root.findall("os/firmware/feature[@enabled='yes']")},
                         {'secure-boot', 'enrolled-keys'})
        self.assertEqual(root.find('devices/tpm/backend').get('version'), '2.0')
        self.start.install = True
        with self.assertRaisesRegex(ValueError, 'No installer'):
            fw.boot_devices(root, self.start)
        self.start.iso_x64 = str(self.iso)
        self.start.sha256 = hashlib.sha256(self.iso.read_bytes()).hexdigest()
        tools = self.pool / 'tools.iso'
        tools.write_bytes(b'drivers')
        self.start.tools_iso = str(tools)
        self.start.tools_sha256 = hashlib.sha256(tools.read_bytes()).hexdigest()
        with patch.object(fw, 'output', side_effect=[INSTALLER, 'Path = setup.ps1']):
            fw.boot_devices(root, self.start)
        self.validate(root)
        self.assertEqual([(cd.find('target').get('dev'), cd.find('source').get('file'))
                          for cd in root.findall("devices/disk[@device='cdrom']") if cd.find('readonly') is not None],
                         [('sdb', str(self.iso)), ('sdc', str(tools))])
        self.assertEqual(self.argv(root), ['-machine', 'i8042=off'])
        with self.assertRaisesRegex(ValueError, 'empty'):
            fw.boot_devices(self.root, self.start)
        self.start.install = False
        with self.assertRaisesRegex(ValueError, 'install'):
            fw.boot_devices(ET.fromstring(xml), self.start)

    def test_tools_are_independent_pinned_and_not_unattended(self):
        self.start.tools_iso = str(self.iso)
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            fw.boot_devices(self.root, self.start)
        self.start.tools_sha256 = '0' * 64
        with self.assertRaisesRegex(ValueError, 'mismatch'):
            fw.boot_devices(self.root, self.start)
        self.start.tools_sha256 = self.define.sha256
        for listing in ['Path = AutoUnattend.XML', 'Path = Unattend.xml', INSTALLER]:
            with self.subTest(listing=listing), patch.object(fw, 'output', return_value=listing), \
                    self.assertRaises(ValueError):
                fw.boot_devices(self.root, self.start)
        with patch.object(fw, 'output', return_value='Path = setup.ps1'):
            fw.boot_devices(self.root, self.start)
        self.validate(self.root)
        self.assertIsNotNone(self.root.find("devices/disk[@device='cdrom']/readonly"))
        self.assertIsNone(self.root.find("os/boot[@dev='cdrom']"))

    def argv(self, root):
        return [e.get('value') for e in root.findall(fw.Q + 'commandline/' + fw.Q + 'arg')]

    def older_definition(self):
        """As defined before PS/2 was removed: no saved arguments or USB keyboard."""
        root = ET.fromstring(ET.tostring(self.root))
        root.remove(root.find(fw.Q + 'commandline'))
        root.remove(root.find('pm'))
        root.find('devices').remove(root.find("devices/input[@type='keyboard']"))
        return root

    def test_older_definition_still_boots_unchanged(self):
        root = self.older_definition()
        before = ET.tostring(root)
        fw.boot_devices(root, self.start)
        self.assertEqual(ET.tostring(root), before)

    def test_rejects_any_other_saved_qemu_argument(self):
        def command(root):
            return root.find(fw.Q + 'commandline')

        def keyboard(root):
            return root.find("devices/input[@type='keyboard']")

        hostile = {
            'extra argument': lambda r: ET.SubElement(command(r), fw.Q + 'arg', value='-snapshot'),
            'modified value': lambda r: command(r)[1].set('value', 'i8042=off,accel=tcg'),
            'other option': lambda r: command(r)[0].set('value', '-device'),
            'reordered': lambda r: command(r).__setitem__(slice(None), list(command(r))[::-1]),
            'environment': lambda r: ET.SubElement(command(r), fw.Q + 'env', name='LD_PRELOAD', value='x'),
            'empty': lambda r: command(r).clear(),
            'second commandline': lambda r: ET.SubElement(r, fw.Q + 'commandline'),
            'no keyboard': lambda r: r.find('devices').remove(keyboard(r)),
            'other alias': lambda r: keyboard(r).find('alias').set('name', 'ua-other'),
            'camera port': lambda r: keyboard(r).find('address').set('port', '2'),
            'ps2 keyboard': lambda r: keyboard(r).set('bus', 'ps2'),
        }
        for name, change in hostile.items():
            root = ET.fromstring(ET.tostring(self.root))
            change(root)
            with self.subTest(name), self.assertRaisesRegex(ValueError, 'Saved QEMU arguments'):
                fw.boot_devices(root, self.start)

    def occ_runtime(self):
        def trusted(value, *, pool=False):
            if pool:
                self.assertEqual(value, f'/run/user/{os.getuid()}')
                return self.pool
            return Path(value)
        self.enterContext(patch.object(fw, 'trusted_path', side_effect=trusted))
        self.start.occ = True
        return self.pool / 'occ-passt.sock'

    def test_occ_allows_absent_socket_but_rejects_non_socket(self):
        path = self.occ_runtime()
        with patch.object(fw, 'output', return_value='QEMU emulator version 9.2.0'):
            root = ET.fromstring(ET.tostring(self.root))
            fw.boot_devices(root, self.start)
            self.assertEqual(json.loads(self.argv(root)[3])['addr'], {'type': 'unix', 'path': str(path)})
            path.touch()
            with self.assertRaisesRegex(ValueError, 'socket'):
                fw.boot_devices(ET.fromstring(ET.tostring(self.root)), self.start)
            path.unlink()
            path.symlink_to(self.iso)
            with self.assertRaisesRegex(ValueError, 'socket'):
                fw.boot_devices(ET.fromstring(ET.tostring(self.root)), self.start)
            path.unlink()

    def test_occ_adds_one_transient_reconnecting_nic_on_its_own_port(self):
        path = self.occ_runtime()
        ET.SubElement(self.root.find('devices'), 'controller', type='pci', index='0', model='pcie-root')
        ET.SubElement(self.root.find('devices'), 'controller', type='pci', index='1', model='pcie-root-port')
        with socket.socket(socket.AF_UNIX) as listener:
            listener.bind(str(path))
            listener.listen()
            for version, retry in [('8.2.2', {'reconnect': 1}), ('9.2.0', {'reconnect-ms': 1000})]:
                root = ET.fromstring(ET.tostring(self.root))
                with patch.object(fw, 'output', return_value='QEMU emulator version ' + version):
                    fw.boot_devices(root, self.start)
                self.validate(root)
                self.assertEqual(root.find('devices/interface/mac').get('address'), '52:54:00:b8:ea:18')
                self.assertEqual(root.find("devices/controller[@index='2']/alias").get('name'), 'ua-occ-port')
                self.assertEqual(len(root.findall(fw.Q + 'commandline')), 1)
                self.assertEqual(self.argv(root)[:2], ['-machine', 'i8042=off'])
                argv = self.argv(root)[2:]
                self.assertEqual(argv[::2], ['-netdev', '-device'])
                self.assertEqual(json.loads(argv[1]), {'type': 'stream', 'id': 'vpnnet0', 'server': False,
                                                        'addr': {'type': 'unix', 'path': str(path)}, **retry})
                self.assertEqual(json.loads(argv[3]), {'driver': 'virtio-net-pci', 'netdev': 'vpnnet0',
                                                        'mac': '52:54:00:b8:ea:19', 'bus': 'ua-occ-port', 'addr': '0x0'})
            older = self.older_definition()
            with patch.object(fw, 'output', return_value='QEMU emulator version 9.2.0'):
                fw.boot_devices(older, self.start)
            self.assertEqual(self.argv(older)[::2], ['-netdev', '-device'])
        self.start.occ = False
        fw.boot_devices(self.root, self.start)
        self.assertEqual(self.argv(self.root), ['-machine', 'i8042=off'])
        self.assertIsNone(self.root.find("devices/controller[@index='2']"))

    @unittest.skipUnless(shutil.which('qemu-img'), 'requires qemu-img')
    def test_prepared_base_is_not_copied_or_modified(self):
        base = self.pool / 'template.qcow2'
        subprocess.run(['qemu-img', 'create', '-q', '-f', 'qcow2', str(base), '80G'], check=True)
        before = base.read_bytes()
        self.define.iso_x64 = self.define.sha256 = None
        self.define.base_x64 = str(base)
        with self.assertRaisesRegex(ValueError, 'read-only'):
            fw.check_base(base)
        base.chmod(0o400)
        info = fw.output('qemu-img', 'info', '--output=json', str(base))
        with patch.object(fw, 'output', side_effect=[info, WINDOWS.replace('x86_64', 'aarch64')]):
            with self.assertRaisesRegex(ValueError, 'x64 Windows'):
                fw.check_base(base)
        with patch.object(fw, 'output', side_effect=['dbus', info, WINDOWS]):
            fw.define(self.conn, 1, self.define)
        self.assertEqual(base.read_bytes(), before)
        overlay = self.pool / 'work/windows.qcow2'
        data = json.loads(fw.output('qemu-img', 'info', '--output=json', str(overlay)))
        self.assertEqual(data['backing-filename'], str(base))
        self.assertEqual(data['virtual-size'], 80 << 30)
        overlay.chmod(0o400)
        with self.assertRaisesRegex(ValueError, 'standalone'):
            fw.check_base(overlay)

    def test_no_overwrite_or_symlink_following(self):
        self.conn.listAllDomains.return_value = [SimpleNamespace(name=lambda: 'work')]
        with self.assertRaisesRegex(ValueError, 'redefine'):
            fw.define(self.conn, 1, self.define)
        self.conn.listAllDomains.return_value = []
        directory = self.pool / 'work'
        directory.symlink_to(self.pool / 'missing')
        with self.assertRaisesRegex(ValueError, 'reuse'):
            fw.define(self.conn, 1, self.define)
        hidden = self.pool / 'alias'
        hidden.symlink_to(self.pool, target_is_directory=True)
        for unsafe in [str(hidden / self.iso.name), str(self.pool / '../' / self.pool.name / self.iso.name), 'iso']:
            with self.assertRaises(ValueError):
                fw.trusted_path(unsafe)
        self.pool.chmod(0o755)
        with self.assertRaisesRegex(ValueError, 'private'):
            fw.trusted_path(str(self.pool), pool=True)
        self.conn.defineXMLFlags.assert_not_called()

    def test_rejects_bad_pins_and_arm_installer_before_creating_storage(self):
        for digest in [None, '0' * 64, self.define.sha256]:
            self.define.sha256 = digest
            with patch.object(fw, 'output', side_effect=['dbus', INSTALLER.replace('x64', 'aa64')]):
                with self.assertRaises(ValueError):
                    fw.define(self.conn, 1, self.define)
            self.assertFalse((self.pool / 'work').exists())

    def test_workspace_identity_and_no_saved_media_or_second_console(self):
        for change in ['workspace', 'audio', 'graphics', 'commandline']:
            root = ET.fromstring(ET.tostring(self.root))
            if change == 'workspace':
                root.find('metadata/' + fw.SF + 'workspace').set('id', 'another')
            elif change == 'audio':
                root.find('devices/audio').set('type', 'pipewire')
            elif change == 'graphics':
                ET.SubElement(root.find('devices'), 'graphics', type='spice')
            else:
                ET.SubElement(root, fw.Q + 'commandline')
            with self.subTest(change=change), self.assertRaises(ValueError):
                fw.boot_devices(root, self.start)

    def test_read_only_boot_check_uses_saved_devices_and_never_starts_or_opens_camera(self):
        self.start.uuid = self.root.findtext('uuid')
        guest = self.conn.lookupByUUIDString.return_value
        guest.name.return_value = 'work'
        guest.hasManagedSaveImage.return_value = guest.autostart.return_value = False
        guest.XMLDesc.return_value = ET.tostring(self.root)
        flags = SimpleNamespace(VIR_DOMAIN_XML_INACTIVE=2, VIR_DOMAIN_START_VALIDATE=16)
        for running in (True, False):
            guest.isActive.return_value = running
            self.start.check_only = True
            fw.start(self.conn, flags, self.start)
            guest.XMLDesc.assert_called_with(2)
            self.start.workspace = 'wrong'
            with self.assertRaisesRegex(ValueError, 'workspace'):
                fw.start(self.conn, flags, self.start)
            self.start.workspace = WORKSPACE
            self.conn.createXML.assert_not_called()
        guest.isActive.return_value = True
        self.start.check_only = False
        with self.assertRaisesRegex(ValueError, 'powered-off'):
            fw.start(self.conn, flags, self.start)
        self.start.check_only = True
        self.start.blurcam = '/dev/video10'
        with patch.object(os, 'open') as opened, self.assertRaisesRegex(ValueError, 'camera'):
            fw.start(self.conn, flags, self.start)
        opened.assert_not_called()
        self.conn.createXML.assert_not_called()

    def test_private_profile_must_be_installable_before_the_graph_is_started(self):
        tools = self.pool / 'tools'
        tools.mkdir()
        tool = tools / 'fleet-windows'
        tool.touch()
        self.start.audio = 'speaker'
        with patch.object(fw, '__file__', str(tool)):
            with self.assertRaisesRegex(FileNotFoundError, 'fleet-windows-pipewire.conf'):
                fw.boot_devices(ET.fromstring(ET.tostring(self.root)), self.start)
            (tools / 'fleet-windows-pipewire.conf').touch()
            tools.chmod(0o775)
            with self.assertRaisesRegex(ValueError, 'Untrusted parent directory'):
                fw.boot_devices(ET.fromstring(ET.tostring(self.root)), self.start)

    def test_private_duplex_and_recipe_camera_are_per_boot(self):
        self.start.audio = 'speaker'
        self.start.blurcam = '/dev/video10'
        self.start.rdev = os.makedev(81, 10)
        self.start.uuid = self.root.findtext('uuid')
        guest = self.conn.lookupByUUIDString.return_value
        guest.name.return_value = 'work'
        guest.isActive.return_value = guest.hasManagedSaveImage.return_value = guest.autostart.return_value = False
        guest.XMLDesc.return_value = ET.tostring(self.root)
        camera = SimpleNamespace(st_mode=stat.S_IFCHR, st_rdev=self.start.rdev)
        sock = SimpleNamespace(st_mode=stat.S_IFSOCK, st_uid=os.getuid())
        resolve = Path.resolve
        def virtual(path, **options):
            if str(path) == '/sys/class/video4linux/video10':
                return Path('/sys/devices/virtual/video4linux/video10')
            return resolve(path, **options)

        with patch.object(Path, 'resolve', virtual), \
                patch.object(os, 'open', return_value=99999), patch.object(os, 'fstat', return_value=camera), \
                patch.object(os, 'close'), patch.object(Path, 'lstat', return_value=sock), \
                patch.object(fw, 'output', side_effect=[json.dumps(self.nodes), '"usb-video"', 'v4l2', CAMERA]):
            fw.start(self.conn, SimpleNamespace(VIR_DOMAIN_XML_INACTIVE=2, VIR_DOMAIN_START_VALIDATE=16), self.start)
        self.conn.defineXMLFlags.assert_not_called()
        xml, flags = self.conn.createXML.call_args.args
        self.assertEqual(flags, 16)
        root = ET.fromstring(xml)
        self.validate(root)
        audio = root.find('devices/audio')
        self.assertEqual(audio.get('type'), 'pipewire')
        self.assertEqual(root.find('metadata/' + fw.SF + 'workspace').get('audio'), 'speaker')
        self.assertEqual(audio.find('input').get('name'), REMOTE + '.mic')
        self.assertEqual(audio.find('output').get('name'), REMOTE + '.speaker')
        self.assertEqual(audio.find('input/settings').get('channels'), '1')
        self.assertEqual(audio.find('output/settings').get('channels'), '2')
        self.assertEqual(audio.find('output/settings').get('frequency'), '48000')
        command = root.find(fw.Q + 'commandline')
        env = {e.get('name'): e.get('value') for e in command.findall(fw.Q + 'env')}
        self.assertEqual(env['PIPEWIRE_REMOTE'], REMOTE)
        self.assertTrue(Path(env['PIPEWIRE_CONFIG_NAME']).is_file())
        self.assertIn('node.autoconnect = false', env['PIPEWIRE_PROPS'])
        self.assertIn(REMOTE + '.windows.' + self.start.uuid, env['PIPEWIRE_PROPS'])
        for rule in ('dont-fallback', 'dont-reconnect', 'dont-move'):
            self.assertIn(f'node.{rule} = true', env['PIPEWIRE_PROPS'])
        argv = [e.get('value') for e in command.findall(fw.Q + 'arg')]
        self.assertEqual(argv[:2], ['-machine', 'i8042=off'])
        self.assertEqual(env['TJ_RESTART'], '1')
        self.assertIsNone(self.root.find(f"{fw.Q}commandline/{fw.Q}env[@name='TJ_RESTART']"))
        self.assertIn('v4l2,id=cam,device=/dev/video10', argv)
        self.assertIn('{"driver": "usb-video", "id": "windows-camera", "bus": "ua-sfusb.0", "videodev": "cam", "port": "2"}', argv)

    def test_links_only_matching_guest_streams_and_undoes_partial_bind(self):
        guest = self.conn.lookupByUUIDString.return_value
        guest.name.return_value = self.start.domain
        self.start.uuid = guest.UUIDString.return_value = self.root.findtext('uuid')
        self.root.find('devices/audio').set('type', 'pipewire')
        meta = self.root.find('metadata/' + fw.SF + 'workspace')
        meta.set('audio', 'speaker')
        self.start.command, self.start.role = 'bind-audio', 'duplex'
        guest.XMLDesc.return_value = ET.tostring(self.root)
        with self.assertRaisesRegex(ValueError, 'direction'):
            fw.bind_audio(self.conn, self.start)
        meta.set('audio', 'duplex')
        guest.XMLDesc.return_value = ET.tostring(self.root)
        name = REMOTE + '.windows.' + self.start.uuid
        for kind in ['Input', 'Output']:
            self.nodes.append({'type': 'PipeWire:Interface:Node', 'info': {'props': {
                'node.name': name, 'media.class': f'Stream/{kind}/Audio', 'node.autoconnect': False,
                'node.dont-fallback': True, 'node.dont-reconnect': True}}})
        for index, port in enumerate(('capture_MONO', 'playback_MONO', 'input_MONO', 'output_MONO')):
            self.nodes[index]['id'] = index
            self.nodes.append({'id': index + 10, 'type': 'PipeWire:Interface:Port', 'info': {'props': {
                'node.id': index, 'port.name': port}}})
        (self.pool / REMOTE).touch()
        with patch.object(fw, 'audio_runtime', return_value=self.pool), \
                patch.object(fw, 'output', return_value='-L, --linger') as options, \
                patch.object(subprocess, 'check_output', side_effect=lambda *a, **kw: json.dumps(self.nodes)), \
                patch.object(subprocess, 'run', side_effect=[None, OSError('link failed'), None]) as run:
            with self.assertRaises(OSError):
                fw.bind_audio(self.conn, self.start)
            self.assertEqual([call.args[0][3:] for call in run.call_args_list], [
                ['-L', name + ':output_MONO', REMOTE + '.speaker:playback_MONO'],
                ['-L', REMOTE + '.mic:capture_MONO', name + ':input_MONO'],
                ['-d', name + ':output_MONO', REMOTE + '.speaker:playback_MONO']])
            options.return_value = '-w, --wait'
            self.nodes[3]['info']['props']['node.name'] = 'other'
            with self.assertRaises(ValueError):
                fw.bind_audio(self.conn, self.start)
            self.nodes[3]['info']['props']['node.name'] = name
            self.nodes.append({'type': 'PipeWire:Interface:Link', 'info': {
                'output-port-id': 13, 'input-port-id': 11}})
            run.reset_mock()
            run.side_effect = OSError('mic failed')
            with self.assertRaises(OSError):
                fw.bind_audio(self.conn, self.start)
            self.assertEqual([call.args[0][3:] for call in run.call_args_list],
                             [['-w', REMOTE + '.mic:capture_MONO', name + ':input_MONO']])
            self.nodes[-1]['info']['input-port-id'] = 77
            with self.assertRaisesRegex(ValueError, 'shared'):
                fw.bind_audio(self.conn, self.start)

    def test_no_audio_fallback_if_missing_or_graph_is_shared(self):
        with self.assertRaisesRegex(ValueError, 'private workspace PipeWire graph'):
            fw.audio_endpoints(REMOTE)
        sock = SimpleNamespace(st_mode=stat.S_IFSOCK, st_uid=os.getuid())
        for nodes in [self.nodes[:1], self.nodes + [node('Sink', 'host')],
                      [node('Source', 'other.mic'), self.nodes[1]]]:
            with patch.object(Path, 'lstat', return_value=sock), \
                    patch.object(fw, 'output', return_value=json.dumps(nodes)), self.assertRaises(ValueError):
                fw.audio_endpoints(REMOTE)

    def test_no_camera_fallback_or_unsupported_modes(self):
        fw.camera_modes(CAMERA.replace('640/360', '1280/720').replace('640x360', '1280x720')
                        .replace('15.000', '30.000'), LABEL)
        for old, new in [('v4l2 loopback', 'uvcvideo'), (LABEL, 'BlurCam'), ('NV12', 'YUYV'),
                         ('640x360', '1280x720'), ('640/360', '1920/1080'), ('15.000', '60.000')]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                fw.camera_modes(CAMERA.replace(old, new), LABEL)
        self.start.blurcam = '/dev/video10'
        with patch.object(fw, 'output', return_value='usb-tablet'), self.assertRaisesRegex(ValueError, 'usb-video'):
            fw.boot_devices(self.root, self.start)

    def test_attach_passt_net_replaces_user_interface_when_socket_exists(self):
        sock = self.pool / 'win-vdi-passt.sock'
        with patch.object(Path, 'is_socket', return_value=True):
            fw.attach_passt_net(self.root, sock)
        self.assertIsNone(self.root.find("devices/interface[@type='user']"))
        args = [el.get('value') for el in self.root.findall(f'{fw.Q}commandline/{fw.Q}arg')][-4:]
        self.assertEqual(args[0], '-netdev')
        self.assertEqual(json.loads(args[1])['addr']['path'], str(sock))
        self.assertEqual(args[2], '-device')
        self.assertEqual(json.loads(args[3])['driver'], 'virtio-net-pci')
