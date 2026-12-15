"""The VPN tabs come from the profile's [[vpn]] entries; no display needed."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from workstation_actions import argv_of, vpn_tabs
sys.path.pop(0)

ACTION = {"label": "Status", "command": ["tool", "{domain}"]}


class VpnTabs(unittest.TestCase):
    def test_each_vpn_with_actions_gets_a_tab_titled_from_its_name(self):
        cfg = {"vpn": [{"name": "Work", "actions": [ACTION]},
                       {"name": "Lab", "socket": "/x"},
                       {"name": " Home ", "actions": [ACTION]}]}
        self.assertEqual([title for title, _ in vpn_tabs(cfg)], ["Work VPN", "Home VPN"])

    def test_nameless_vpn_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "needs a name"):
            vpn_tabs({"vpn": [{"actions": [ACTION]}]})

    def test_no_vpn_means_no_tabs(self):
        self.assertEqual(vpn_tabs({}), [])

    def test_domain_is_substituted_and_shell_strings_are_refused(self):
        self.assertEqual(argv_of(ACTION, "demo"), ["tool", "demo"])
        with self.assertRaises(ValueError):
            argv_of({"label": "x", "command": "tool --flag"}, "demo")


if __name__ == "__main__":
    unittest.main()
