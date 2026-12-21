import sys
import unittest
from pathlib import Path
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from workstation_display import boot_resolution, current_monitor, monitor_choices, parse

MONITORS = [{'id': 0, 'name': 'eDP-1', 'width': 3024, 'height': 1964, 'focused': True},
            {'id': 2, 'name': 'DP-3', 'width': 3840, 'height': 1600, 'focused': False},
            {'id': 1, 'name': 'DP-6', 'width': 3840, 'height': 2160, 'focused': False}]
VIEWERS = [{'class': 'org.remmina.Remmina', 'title': 'other-vm', 'monitor': 1},
           {'class': 'org.remmina.Remmina', 'title': 'demo', 'monitor': 2}]


class Sizes(unittest.TestCase):
    def test_a_picked_monitor_entry_and_a_typed_size_both_parse(self):
        self.assertEqual(parse('3840x1600 · DP-3 (viewer is here)'), '3840x1600')
        self.assertEqual(parse(' 2560 × 1080 '), '2560x1080')

    def test_text_the_guest_cannot_take_is_not_a_size(self):
        for text in ('', 'DP-3', '3840', '320x200', '9000x1600', '3840x'):
            self.assertIsNone(parse(text), text)


class Monitors(unittest.TestCase):
    def test_current_is_this_vms_viewer_monitor_not_the_focused_one(self):
        self.assertEqual(current_monitor(MONITORS, VIEWERS, 'demo')['name'], 'DP-3')

    def test_without_a_viewer_the_focused_monitor_is_current(self):
        self.assertEqual(current_monitor(MONITORS, VIEWERS[:1], 'demo')['name'], 'eDP-1')
        self.assertIsNone(current_monitor([dict(m, focused=False) for m in MONITORS], [], 'demo'))

    def test_the_current_monitor_comes_first_and_is_marked(self):
        self.assertEqual(list(monitor_choices(MONITORS, MONITORS[1]).items()),
                         [('3840x1600', 'DP-3 (current)'), ('3024x1964', 'eDP-1'), ('3840x2160', 'DP-6')])

    def test_two_monitors_of_one_size_share_an_entry(self):
        twins = [{'id': 0, 'name': 'DP-1', 'width': 2560, 'height': 1440},
                 {'id': 1, 'name': 'DP-2', 'width': 2560, 'height': 1440}]
        self.assertEqual(monitor_choices(twins, None), {'2560x1440': 'DP-1, DP-2'})


class BootSize(unittest.TestCase):
    def test_only_the_resizable_display_has_a_start_size(self):
        root = ET.fromstring(
            "<domain><devices><video><model type='ramfb' primary='yes'/></video>"
            "<video><model type='virtio' heads='1'><resolution x='2240' y='1400'/></model>"
            "<alias name='ua-dynamic-gpu'/></video></devices></domain>")
        self.assertEqual(boot_resolution(root).attrib, {'x': '2240', 'y': '1400'})
        root.find('devices').remove(root.findall('devices/video')[1])
        self.assertIsNone(boot_resolution(root))


if __name__ == '__main__':
    unittest.main()
