"""The VPN tabs come from the profile's [[vpn]] entries; no display needed."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from workstation_actions import argv_of, availability, vpn_tabs
sys.path.pop(0)

ACTION = {"label": "Status", "command": ["tool", "{domain}"]}


class VpnTabs(unittest.TestCase):
    def test_each_vpn_with_actions_gets_a_tab_titled_from_its_name(self):
        cfg = {"vpn": [{"name": "Work", "actions": [ACTION]},
                       {"name": "Lab", "socket": "/x"},
                       {"name": " Home ", "actions": [ACTION]}]}
        self.assertEqual([title for title, _, _ in vpn_tabs(cfg)], ["Work VPN", "Home VPN"])

    def test_nameless_vpn_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "needs a name"):
            vpn_tabs({"vpn": [{"actions": [ACTION]}]})

    def test_no_vpn_means_no_tabs(self):
        self.assertEqual(vpn_tabs({}), [])

    def test_domain_is_substituted_and_shell_strings_are_refused(self):
        self.assertEqual(argv_of(ACTION, "demo"), ["tool", "demo"])
        with self.assertRaises(ValueError):
            argv_of({"label": "x", "command": "tool --flag"}, "demo")


class Steps(unittest.TestCase):
    LABELS = {"up": "agent", "on": "connected", "vm": "VM running"}

    def test_a_step_waits_for_every_prerequisite_and_says_which(self):
        step = {"requires": ["up", "on"]}
        self.assertEqual(availability(step, {}, self.LABELS), (False, "Waiting for: agent, connected"))
        self.assertEqual(availability(step, {"up": True}, self.LABELS), (False, "Waiting for: connected"))
        self.assertEqual(availability(step, {"up": True, "on": True}, self.LABELS), (True, ""))

    def test_unknown_state_never_unlocks_a_step(self):
        self.assertFalse(availability({"requires": ["up"]}, {"up": None}, self.LABELS)[0])

    def test_blocked_by_disables_a_step_that_is_not_needed(self):
        step = {"blocked_by": ["vm"]}
        self.assertEqual(availability(step, {"vm": True}, self.LABELS), (False, "Not needed now: VM running"))
        self.assertTrue(availability(step, {"vm": False}, self.LABELS)[0])

    def test_a_step_without_conditions_is_always_available(self):
        self.assertTrue(availability({}, {}, self.LABELS)[0])

    def test_profile_conditions_must_name_a_declared_check(self):
        check = {"name": "up", "label": "agent", "command": ["true"]}
        ok = {"vpn": [{"name": "W", "checks": [check], "actions": [{**ACTION, "requires": ["up"], "done": "up"}]}]}
        self.assertEqual(len(vpn_tabs(ok)), 1)
        for key in ("requires", "blocked_by"):
            bad = {"vpn": [{"name": "W", "checks": [check], "actions": [{**ACTION, key: ["typo"]}]}]}
            with self.assertRaisesRegex(ValueError, "unknown check"):
                vpn_tabs(bad)
        bad = {"vpn": [{"name": "W", "checks": [check], "actions": [{**ACTION, "done": "typo"}]}]}
        with self.assertRaisesRegex(ValueError, "unknown check"):
            vpn_tabs(bad)

    def test_check_names_must_be_unique(self):
        check = {"name": "up", "label": "agent", "command": ["true"]}
        with self.assertRaisesRegex(ValueError, "unique name"):
            vpn_tabs({"vpn": [{"name": "W", "checks": [check, check], "actions": [ACTION]}]})


if __name__ == "__main__":
    unittest.main()
