"""Check the combined cut, delay chains and pulse groups against the lean mapping."""

import json
import os
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest

from surfing.single_rail import lean_combo, map as mapper, retime


class LeanComboTest(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("SKY130HD"), "set SKY130HD to the test library directory")
    def test_combined_mapping(self):
        liberty = Path(os.environ["SKY130HD"]) / mapper.TT
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "lean"
            out = Path(tmp) / "combined"
            with tarfile.open(Path(__file__).with_name("evidence") / "lean2.tar.xz") as archive:
                archive.extractall(source, filter="data")
            report = lean_combo.build(source, out, liberty)
            design = json.loads((out / "design.json").read_text())
            cells = {cell["name"]: cell for cell in design["cells"]}
            self.assertEqual([b["relays"] for b in design["banks"]], [15, 10])
            self.assertEqual(cells["g239"]["pins"]["A1"], "q0_233")
            self.assertEqual(cells["g237"]["pins"]["B1"], "n171")
            self.assertEqual(cells["l0_36"]["pins"]["D"], "n36")
            self.assertEqual(cells["l0_36"]["pins"]["E"], "eroot0")
            self.assertEqual(cells["l1_43"]["pins"]["E"], "eleaf1_1")
            self.assertCountEqual([e["sink"] for e in report["edits"] if e["cell"].endswith("dlygate4sd3_1")],
                                  ["l0_265/D", "l0_34/D"])
            self.assertEqual(report["mapped_sha256"], retime.digest(out / "mapped.v"))
            self.assertIn("Networks are equivalent", (out / "cec.log").read_text())


if __name__ == "__main__":
    unittest.main()
