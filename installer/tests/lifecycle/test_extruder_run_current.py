from __future__ import annotations

import unittest
from types import SimpleNamespace

from installer.runtime.manifest import load_manifest
from installer.runtime.models import PatchLedgerEntry
from installer.runtime.patches import INSTALL_APPLIED, INSTALL_NOOP_DESIRED, USER_MODIFIED, classify_install_patch
from installer.tests.helpers import REPO_ROOT

FIRMWARES = ("01.01.02.01", "01.01.02.02", "smart5-01.01.02.01")


class ExtruderRunCurrentTest(unittest.TestCase):
    """The Plus 5 and Smart 5 extruder runs at 0.7 A; installs that earlier releases left at 0.6 A move to it."""

    def setUp(self) -> None:
        manifest = load_manifest(REPO_ROOT / "installer/package.yaml")
        self.patch = next(p for p in manifest.patches.set_options if p.id == "extruder_run_current")

    def _prior_state(self, firmware: str, desired: str = "0.6") -> SimpleNamespace:
        return SimpleNamespace(
            runtime_firmware=firmware,
            patch_ledger=(
                PatchLedgerEntry(
                    self.patch.id, self.patch.file, self.patch.section, self.patch.option, "0.857", desired, "applied"
                ),
            ),
        )

    def test_stock_value_moves_to_0_7(self) -> None:
        for firmware in FIRMWARES:
            with self.subTest(firmware=firmware):
                result = classify_install_patch("0.857", self.patch, firmware)
                self.assertEqual((result.classification, result.desired), (INSTALL_APPLIED, "0.7"))

    def test_value_earlier_releases_set_moves_to_0_7(self) -> None:
        for firmware in FIRMWARES:
            with self.subTest(firmware=firmware):
                result = classify_install_patch("0.6", self.patch, firmware, self._prior_state(firmware))
                self.assertEqual((result.classification, result.desired), (INSTALL_APPLIED, "0.7"))
                self.assertIsNone(result.ledger_expected)

    def test_0_6_set_by_hand_stays(self) -> None:
        firmware = FIRMWARES[1]
        self.assertEqual(classify_install_patch("0.6", self.patch, firmware).classification, USER_MODIFIED)
        hand_set = self._prior_state(firmware, desired="0.5")
        self.assertEqual(classify_install_patch("0.6", self.patch, firmware, hand_set).classification, USER_MODIFIED)

    def test_0_7_is_kept(self) -> None:
        result = classify_install_patch("0.7", self.patch, FIRMWARES[1], self._prior_state(FIRMWARES[1]))
        self.assertEqual(result.classification, INSTALL_NOOP_DESIRED)


if __name__ == "__main__":
    unittest.main()
