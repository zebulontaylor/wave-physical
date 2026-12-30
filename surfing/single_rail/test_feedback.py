"""Check the guard and timing constraints for measured input padding."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from surfing.single_rail import balance, feedback


class FeedbackTest(unittest.TestCase):
    def test_transfer_only_matches_same_input_section(self):
        with TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "a", Path(tmp) / "b"
            for path in (a, b):
                path.mkdir()
                cells = [dict(stage=0, name="input"), dict(stage=1, name=path.name)]
                report = dict(base_sha256="cut", cell="delay", load_ff=1.8, stages=[{}, {}])
                (path / "balance.json").write_text(json.dumps(report))
                (path / "design.json").write_text(json.dumps(dict(cells=cells)))
            design, _ = feedback.apply_target(a, b)
            self.assertEqual(design["cells"][1]["name"], "b")
            cells[0]["name"] = "other"
            (b / "design.json").write_text(json.dumps(dict(cells=cells)))
            with self.assertRaisesRegex(ValueError, "same first section"):
                feedback.apply_target(a, b)

    def test_endpoint_delay(self):
        start, edits = feedback.branches({"late": (1381.9, -278), "short": (540, 76.8),
                                          "safe": (1150, -163)}, 1310, 25, "clkdlybuf4s25_1")
        self.assertEqual(start, 1407)
        self.assertEqual([(e["sink"], e["count"]) for e in edits], [("short/D", 1)])

    def test_reject_late_hold_repair(self):
        with self.assertRaisesRegex(ValueError, "miss setup"):
            feedback.branches({"same": (1400, 80)}, 1300, 20, "clkdlybuf4s25_1")

    def test_append_keeps_delay_names_unique(self):
        design = dict(cells=[dict(name="l0", stage=0, pins=dict(D="input", X="out"))])
        edits = [dict(sink="l0/D", count=1, cell="clkdlybuf4s25_1")]
        balance.insert(design, edits)
        with self.assertRaisesRegex(ValueError, "reused delay"):
            balance.insert(design, edits)
        balance.insert(design, edits, first_id=1)
        self.assertEqual(design["cells"][1]["pins"]["A"], "gdelay_0_0_x")
        self.assertEqual(design["cells"][2]["pins"]["D"], "gdelay_1_0_x")
