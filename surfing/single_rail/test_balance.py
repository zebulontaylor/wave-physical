"""Check individual load edits and the optimized dot product mapping."""

import json
import os
from pathlib import Path
import tempfile
import unittest

from surfing.single_rail import balance
from surfing.single_rail import map as mapper


class BalanceTest(unittest.TestCase):
    def test_cannot_skip_and_target_first_stage(self):
        for spread, skip in [(0, False), (-1, False), (800, True)]:
            with self.assertRaisesRegex(ValueError, "first-stage spread"):
                balance.balance(None, None, None, first_spread=spread, skip_first=skip)

    def test_direct_relay_branch(self):
        cells = [
            dict(name="l0", type=mapper.RELAY, stage=0, pins=dict(D="a", X="q")),
            dict(name="l1", type=mapper.RELAY, stage=1, pins=dict(D="q", X="sum0")),
            dict(name="l2", type=mapper.RELAY, stage=1, pins=dict(D="q", X="sum1")),
        ]
        design = dict(inputs=["a"], cells=cells)
        graph = balance.graph(design, 1, None, 1.8)
        self.assertEqual(balance.bounds(graph)["spread_ps"], 0)
        self.assertEqual(graph.inputs["l1/D", "rise"][0].source, ("q", "rise"))
        balance.insert(design, [dict(sink="l1/D", count=2, cell=mapper.PREFIX + "clkdlybuf4s25_1")])
        first, second, sink, sibling = design["cells"][1:]
        self.assertEqual(first["pins"]["A"], "q")
        self.assertEqual(second["pins"]["A"], first["pins"]["X"])
        self.assertEqual(sink["pins"]["D"], second["pins"]["X"])
        self.assertEqual(sibling["pins"]["D"], "q")

    @unittest.skipUnless(os.environ.get("SKY130HD"), "set SKY130HD to the OpenROAD test library directory")
    def test_dot(self):
        liberty = Path(os.environ["SKY130HD"]).resolve() / mapper.TT
        with tempfile.TemporaryDirectory() as tmp:
            base, out = Path(tmp) / "base", Path(tmp) / "balanced"
            original = mapper.compile_dot(base, liberty, 3, pulse=True)
            report = balance.balance(base, out, liberty)
            edited = json.loads((out / "design.json").read_text())
            self.assertTrue(report["edits"])
            self.assertTrue(all(stage["after"]["spread_ps"] < stage["before"]["spread_ps"]
                                for stage in report["stages"]))
            self.assertIn("Networks are equivalent.", (out / "cec.log").read_text())
            for word in (0, 0xffffffff, 0x12abf53d):
                self.assertEqual(mapper.evaluate(original, word), mapper.evaluate(edited, word))


if __name__ == "__main__":
    unittest.main()
