"""Check compact gate retiming and delay placement."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from surfing.single_rail import balance, compact, map as mapper, retime


class RetimeTest(unittest.TestCase):
    def test_only_data_inputs_accept_delays(self):
        design = dict(cells=[
            dict(name="g1", type="xor2_1", pins=dict(A="a", B="b", X="n1")),
            dict(name="l0_1", type=mapper.RELAY, pins=dict(D="n1", E="e", FAST="f", X="out")),
        ])
        retime.check_sinks(design, ["g1/A", "l0_1/D"])
        for sinks in (["g1/X"], ["l0_1/E"], ["l0_1/FAST"], ["g2/A"], ["g1/A", "g1/A"]):
            with self.subTest(sinks=sinks), self.assertRaisesRegex(ValueError, "delay sink"):
                retime.check_sinks(design, sinks)

    @unittest.skipUnless(os.environ.get("SKY130HD"), "set SKY130HD to the test library directory")
    def test_advance_sum8_carry(self):
        liberty = Path(os.environ["SKY130HD"]).resolve() / mapper.TT
        with TemporaryDirectory() as tmp:
            base, source, out = (Path(tmp) / name for name in ("base", "balanced", "retimed"))
            compact.compile_dot(base, liberty, banks=5, depth=3)
            balance.balance(base, source, liberty, 500, allowance=100, first_spread=460, time_limit=1)
            original = (source / "mapped.v").read_bytes()
            with self.assertRaisesRegex(ValueError, "bank 3 exceeds its spread target"):
                retime.retime(source, out, liberty, "g269")
            self.assertFalse(out.exists())
            result = retime.retime(source, out, liberty, "g269", ["g269/A"])
            self.assertEqual((source / "mapped.v").read_bytes(), original)
            design = json.loads((out / "design.json").read_text())
            report = json.loads((out / "balance.json").read_text())
            cells = {c["name"]: c for c in design["cells"]}
            self.assertEqual(cells["g269"]["stage"], 3)
            self.assertEqual(cells["l3_269"]["pins"]["D"], "n269")
            self.assertEqual(cells["g270"]["pins"]["B1"], "q3_269")
            self.assertEqual(report["edits"][-1]["sink"], "g269/A")
            self.assertEqual(result["mapped_sha256"], retime.digest(out / "mapped.v"))
            self.assertEqual(result["mapped_sha256"], report["mapped_sha256"])
            self.assertIn("Networks are equivalent", (out / "cec.log").read_text())
            for stage in report["stages"]:
                self.assertLessEqual(stage["after"]["spread_ps"], stage["target_ps"])
            (source / "mapped.v").write_bytes(original + b"\n")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                retime.retime(source, base / "stale", liberty, "g269", ["g269/A"])


if __name__ == "__main__":
    unittest.main()

