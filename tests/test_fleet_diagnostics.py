import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import fleet_diagnostics as fd


class FleetDiagnosticsTests(unittest.TestCase):
    def test_passt_service_checks_active_mtu_and_version(self):
        bad = list(fd.passt_service_findings("inactive", "ExecStart=/usr/bin/passt", "passt unknown version"))
        self.assertEqual([lvl for lvl, _ in bad], ["problem", "note", "problem"])
        good = list(fd.passt_service_findings(
            "active",
            "ExecStart=/usr/local/libexec/occ-vpn/passt --mtu 1500",
            "passt 2026_01_20.386b5f5",
        ))
        self.assertEqual([lvl for lvl, _ in good], ["ok", "ok", "ok"])

    def test_domain_xml_checks_resolution_and_hostdev(self):
        small_gpu = "<domain><devices><video><model type='virtio' primary='yes'/></video><hostdev/></devices></domain>"
        self.assertEqual([lvl for lvl, _ in fd.domain_xml_findings(small_gpu)], ["note", "note"])
        clean = "<domain><devices><video><model type='virtio' primary='yes'><resolution x='3840' y='2160'/></model></video></devices></domain>"
        self.assertEqual([lvl for lvl, _ in fd.domain_xml_findings(clean)], ["ok", "ok"])

    def test_horizon_shortcuts_require_window_large(self):
        self.assertEqual([lvl for lvl, _ in fd.horizon_shortcut_findings({"a.lnk": ""})], ["note"])
        self.assertEqual([lvl for lvl, _ in fd.horizon_shortcut_findings({"a.lnk": "-desktopLayout windowLarge"})], ["ok"])


if __name__ == "__main__":
    unittest.main()
