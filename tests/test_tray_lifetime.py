"""Offline regression checks. All service, libvirt and desktop calls are mocked."""
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class TrayLifetime(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, 'path', [str(ROOT / 'tools'), str(ROOT), *sys.path]))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.profile = Path(folder.name) / 'test.toml'
        self.profile.write_text(f'domain="test-vm"\ndirectory="{folder.name}"\n')
        with patch.object(sys, 'argv', ['workstation-tray', str(self.profile)]):
            self.tray = runpy.run_path(str(ROOT / 'tools/workstation-tray'))

    def test_background_queries_cannot_spawn_a_daemon(self):
        with patch.dict(os.environ, LIBVIRT_AUTOSTART='1'), patch.object(subprocess, 'check_output') as probe:
            for command in ('domstate', 'vncdisplay'):
                probe.side_effect = subprocess.CalledProcessError(1, 'virsh')
                with self.assertRaises(subprocess.CalledProcessError):
                    self.tray['query_domain'](command)
                args, kwargs = probe.call_args
                self.assertIn('--readonly', args[0])
                self.assertEqual(args[0][-2:], [command, 'test-vm'])
                self.assertEqual(kwargs['env']['LIBVIRT_AUTOSTART'], '0')
            self.assertEqual(probe.call_count, 2)

    def test_disconnected_tray_remains_passive(self):
        item = SimpleNamespace(state='status unavailable')
        menu = SimpleNamespace(resize_process=None, pending=None, mode='', last_fit=None)
        with patch.object(subprocess, 'check_output', side_effect=subprocess.CalledProcessError(1, 'virsh')) as probe, \
             patch.object(subprocess, 'Popen') as launch:
            self.tray['Item'].refresh(item)
            self.tray['Menu'].sync_resolution(menu)
            self.assertEqual(probe.call_count, 1)
            self.assertEqual(probe.call_args.kwargs['env']['LIBVIRT_AUTOSTART'], '0')
            launch.assert_not_called()
            # Automatic fit uses the same passive lookup when a viewer is mapped.
            menu.mode = 'fit'
            probe.side_effect = [b'[{"mapped":true,"title":"test-vm","class":"remmina","size":[1600,1000],"address":"a"}]',
                                 subprocess.CalledProcessError(1, 'virsh')]
            self.tray['Menu'].sync_resolution(menu)
            self.assertEqual(probe.call_args.args[0][-2:], ['vncdisplay', 'test-vm'])
            self.assertEqual(probe.call_args.kwargs['env']['LIBVIRT_AUTOSTART'], '0')
            launch.assert_not_called()

    def test_delayed_guest_restores_saved_mode_without_reopening_viewer(self):
        menu = SimpleNamespace(resize_process=None, pending=None, mode='3840x1600', last_fit=None)
        sync = lambda: self.tray['Menu'].sync_resolution(menu)
        window = b'[{"mapped":true,"title":"test-vm","class":"remmina","size":[1600,1000],"address":"a"}]'
        with patch.object(subprocess, 'check_output', side_effect=lambda args, **_: window if args[0] == 'hyprctl' else b'127.0.0.1:0'), \
             patch.object(subprocess, 'Popen') as resize, patch('time.monotonic') as clock:
            clock.return_value = 0
            resize.return_value.poll.side_effect = [1, 0]
            sync()
            sync()
            self.assertEqual(resize.call_count, 1)
            clock.return_value = 31
            sync()
            self.assertEqual(resize.call_args.args[0][1], '3840x1600')
            self.assertEqual(resize.call_count, 2)
            sync()
            clock.return_value = 300
            sync()
            self.assertEqual(resize.call_count, 2)

    def test_each_menu_launcher_has_its_own_scope(self):
        with patch.object(subprocess, 'Popen') as popen:
            for key, (_, command) in self.tray['ACTIONS'].items():
                self.tray['launch'](key)
                args = popen.call_args.args[0]
                self.assertEqual(args[0], 'systemd-run')
                self.assertIn('--user', args)
                self.assertIn('--scope', args)
                self.assertEqual(args[args.index('--') + 1:], command)

    def test_direct_open_scopes_start_before_any_libvirt_query(self):
        recipe = runpy.run_path(str(ROOT / 'recipe'))
        # Fail scope creation; the launcher must propagate the error without
        # falling back to starting or even probing the VM from its caller.
        with patch.object(sys, 'argv', ['recipe', 'open', '--profile', str(self.profile)]), \
             patch.object(subprocess, 'check_output') as query, \
             patch.object(subprocess, 'run', side_effect=subprocess.CalledProcessError(1, 'systemd-run')) as start:
            with self.assertRaises(subprocess.CalledProcessError):
                recipe['main']()
            query.assert_not_called()
            args = start.call_args.args[0]
            self.assertEqual(args[0], 'systemd-run')
            self.assertIn('--user', args)
            self.assertIn('--scope', args)
            self.assertEqual(args[args.index('--') + 1:],
                             [ROOT / 'tools/start-domain', 'test-vm', '--profile', str(self.profile.resolve())])


if __name__ == '__main__':
    unittest.main()
