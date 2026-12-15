"""Offline lifecycle checks; no session daemon, desktop, devices or guest required."""
import fcntl
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import workstation_power as power
sys.path.pop(0)

IDENTITY = "8e5b90bd-b7db-4340-ac0d-4456b42af105"


class Worker(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, XDG_RUNTIME_DIR=str(root)))
        self.profile = root / "vm.toml"
        self.profile.write_text(f'domain="demo"\ndirectory="{root}"\n')
        self.identity = root / "domain.uuid"
        self.identity.write_text(IDENTITY)
        self.run = self.enterContext(patch.object(power, "run"))
        self.run.return_value.stderr = ""

    def action(self, action):
        return power.perform(action, self.profile, "demo", IDENTITY)

    def test_replaced_profile_cannot_target_replacement_guest(self):
        self.identity.write_text("abc00000-f6a4-8304-79aa-97f2502e193f")
        with self.assertRaisesRegex(ValueError, "identity"):
            self.action("restart")
        self.run.assert_not_called()

    def test_wrong_libvirt_identity_refuses_mutation(self):
        for name, identity in (("renamed", IDENTITY), ("demo", "wrong-uuid")):
            with self.subTest(name=name):
                self.run.return_value.stdout = f"Name: {name}\nUUID: {identity}\nState: running\n"
                with self.assertRaisesRegex(ValueError, "identity"):
                    self.action("shutdown")
                self.assertEqual(len(self.run.call_args_list), 1)
                self.assertTrue(self.run.call_args.kwargs["readonly"])
                self.run.reset_mock()

    def test_second_panel_cannot_interrupt_power_cycle(self):
        with (self.profile.parent / f"workstation-power-{IDENTITY}.lock").open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            with self.assertRaisesRegex(ValueError, "already in progress"):
                self.action("start")
        self.run.assert_not_called()

    def test_restart_timeout_never_forces_off_or_starts(self):
        with patch.object(power, "state_of", return_value="running"), \
             patch.object(power.time, "monotonic", side_effect=[5, 96]):
            with self.assertRaisesRegex(ValueError, "not shut down"):
                self.action("restart")
        self.run.assert_called_once_with([*power.VIRSH, "shutdown", IDENTITY])

    def test_restart_does_not_resume_a_vm_that_paused_during_shutdown(self):
        with patch.object(power, "state_of", side_effect=["running", "paused"]):
            with self.assertRaisesRegex(ValueError, "paused"):
                self.action("restart")
        self.run.assert_called_once_with([*power.VIRSH, "shutdown", IDENTITY])

    def test_cold_restart_observes_shutdown_then_uses_saved_definition(self):
        self.run.return_value.stderr = "Camera unavailable for this boot"
        with patch.object(power, "state_of", side_effect=["running", "in shutdown", "shut off", "running"]), \
             patch.object(power.time, "sleep"):
            message = self.action("restart")
        self.assertIn("Camera unavailable", message)
        self.assertEqual([c.args[0] for c in self.run.call_args_list],
                         [[*power.VIRSH, "shutdown", IDENTITY],
                          [power.TOOLS / "start-domain", IDENTITY, "--profile", str(self.profile)]])

    def test_unsuccessful_boot_not_reported_as_running(self):
        with patch.object(power, "state_of", side_effect=["shut off", "shut off"]):
            with self.assertRaisesRegex(ValueError, "shut off after start"):
                self.action("start")


class Panel(unittest.TestCase):
    def setUp(self):
        self.widget = power.Power.__new__(power.Power)
        self.widget.closed = self.widget.polling = self.widget.busy = False
        self.widget.generation = 0
        self.widget.box = Mock()
        self.widget.state = "running"
        self.widget.domain = "demo"
        self.widget.label = Mock()
        self.widget.on_state = Mock()
        self.widget.report = Mock()
        self.widget.buttons = {key: Mock() for key in ("start", "restart", "shutdown")}
        self.background = self.enterContext(patch.object(power, "in_background"))

    def test_dialog_cancellation_never_dispatches_a_shutdown(self):
        with patch.object(power.Gtk, "MessageDialog") as factory:
            dialog = factory.return_value
            dialog.run.return_value = power.Gtk.ResponseType.CANCEL
            self.widget.clicked(None, "shutdown")
        dialog.set_default_response.assert_called_once_with(power.Gtk.ResponseType.CANCEL)
        self.background.assert_not_called()

    def test_disconnected_probe_disables_actions_until_recovery(self):
        self.widget.poll()
        self.background.call_args.args[1](None, "connection lost")
        for button in self.widget.buttons.values():
            button.set_sensitive.assert_called_with(False)
        self.widget.on_state.assert_called_with("unavailable")
        self.widget.poll()
        self.background.call_args.args[1]("shut off", "")
        self.widget.buttons["start"].set_sensitive.assert_called_with(True)
        self.widget.buttons["restart"].set_sensitive.assert_called_with(False)
        self.widget.on_state.assert_called_with("shut off")

    def test_sample_predating_restart_completion_is_discarded(self):
        self.widget.poll()
        stale = self.background.call_args.args[1]
        self.widget.finished("Restart completed", "")
        stale("shut off", "")
        self.widget.on_state.assert_not_called()
        self.background.call_args.args[1]("running", "")
        self.widget.buttons["restart"].set_sensitive.assert_called_with(True)
        self.widget.buttons["start"].set_sensitive.assert_called_with(False)

    def test_confirmed_restart_is_handed_off_only_once_and_survives_close(self):
        self.widget.profile = Path("vm.toml")
        self.widget.uuid = IDENTITY
        self.widget.timer = 1
        with patch.object(power.Gtk, "MessageDialog") as factory, \
             patch.object(power.subprocess, "Popen") as launch, patch.object(power.GLib, "source_remove"):
            factory.return_value.run.return_value = power.Gtk.ResponseType.OK
            self.widget.clicked(None, "restart")
            self.widget.clicked(None, "restart")
            self.widget.close()
        launch.assert_called_once()
        args = launch.call_args.args[0]
        self.assertIn("--scope", args[:args.index("--")])
        self.assertEqual(args[-4:], ["restart", "vm.toml", "demo", IDENTITY])
        launch.return_value.terminate.assert_not_called()
        launch.return_value.kill.assert_not_called()

    def test_closed_panel_ignores_outstanding_poll_and_action(self):
        self.widget.poll()
        self.widget.timer = 1
        with patch.object(power.GLib, "source_remove"):
            self.widget.close()
        self.background.call_args.args[1]("shut off", "")
        self.widget.finished("VM powered off.", "")
        self.widget.label.set_text.assert_not_called()
        self.widget.on_state.assert_not_called()
        self.widget.report.assert_not_called()
        self.assertFalse(self.widget.poll())


if __name__ == "__main__":
    unittest.main()
