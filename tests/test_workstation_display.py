"""Which display size is restored after a boot; no VM or display needed."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from workstation_controls import refit_target, remember_size
sys.path.pop(0)

BOOT = "2240x1400"


class Refit(unittest.TestCase):
    def setUp(self):
        self.last = Path(self.enterContext(tempfile.TemporaryDirectory())) / "last-resolution"

    def test_saved_preset_wins_over_the_remembered_size(self):
        self.last.write_text("2560x1600\n")
        self.assertEqual(refit_target("3840x1600", self.last, BOOT), "3840x1600")

    def test_fit_mode_restores_the_last_size_the_user_had(self):
        remember_size("3840x1600", BOOT, self.last)
        self.assertEqual(refit_target("fit", self.last, BOOT), "3840x1600")

    def test_the_boot_default_is_never_remembered_so_a_boot_cannot_overwrite_the_choice(self):
        remember_size("3840x1600", BOOT, self.last)
        remember_size(BOOT, BOOT, self.last)
        remember_size("", BOOT, self.last)
        remember_size("Unavailable", BOOT, self.last)
        self.assertEqual(self.last.read_text().strip(), "3840x1600")

    def test_nothing_to_do_when_nothing_is_remembered_or_the_vm_boots_at_that_size(self):
        self.assertIsNone(refit_target("fit", self.last, BOOT))
        self.assertIsNone(refit_target(BOOT, self.last, BOOT))


if __name__ == "__main__":
    unittest.main()
