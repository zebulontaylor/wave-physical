"""Exercise placement on two banks with shared pulse roots and a fixed tap."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from surfing.single_rail import wave_place


class WavePlaceTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.mapped = sha256(b"fixture").hexdigest()
        (self.folder / "mapped.v").write_bytes(b"fixture")
        self.design = dict(
            inputs=["a"], outputs=["out"], phases=["f0", "f1"], evaluates=["e0", "e1"],
            sha256={"mapped.v": self.mapped},
            cells=[
                dict(name="r0", type="pulse_relay", stage=0,
                     pins=dict(D="a", E="e0", FAST="f0", X="x")),
                dict(name="g", type="inv_1", stage=1, pins=dict(A="x", Y="d")),
                dict(name="r1", type="pulse_relay", stage=1,
                     pins=dict(D="d", E="e1", FAST="f1", X="out")),
            ])
        (self.folder / "design.json").write_text(json.dumps(self.design))
        self.geometry = self.folder / "wave_before.tsv"
        self.geometry.write_text("""dbu 1000
row 0 0 30000 500 R0
row 2700 0 30000 500 MX
row 5400 0 30000 500 R0
cell tap 6000 0 500 0
cell r0 2000 0 2000 1
pin r0 D INPUT 2300 1200
pin r0 E INPUT 2700 1200
pin r0 FAST INPUT 3300 1200
pin r0 X OUTPUT 3700 1200
cell g 12000 0 2000 1
pin g A INPUT 12300 1200
pin g Y OUTPUT 13700 1200
cell r1 21000 0 2000 1
pin r1 D INPUT 21300 1200
pin r1 E INPUT 21700 1200
pin r1 FAST INPUT 22300 1200
pin r1 X OUTPUT 22700 1200
port a INPUT 0 1200
port e0 INPUT 0 1200
port f0 INPUT 0 1200
port e1 INPUT 18000 1200
port f1 INPUT 18000 1200
port out OUTPUT 18000 1200
""")
        self.plan = dict(mapped_sha256=self.mapped)
        self.layout = wave_place.Layout(self.geometry, self.design)

    def prepare(self, **options):
        (self.folder / "wave_place.json").write_text(json.dumps(dict(self.plan, **options)))
        return wave_place.prepare(self.folder, self.design)

    def test_plan_binding_and_paired_timing(self):
        bank = dict(x_late_ps=260, reset_late_ps=340)
        row = dict(first_ps=50, settled_ps=300, reset_first_ps=75, reset_settled_ps=350,
                   eval_opening_ps=40, eval_closing_ps=90, rise_late_ps=55, eval_early_ps=60,
                   fall_early_ps=70, fast_opening_ps=30)
        bounds = [dict(bank, relays=[dict(row, name=name, **bank)]) for name in ("r0", "r1")]
        plan = self.prepare(bounds=bounds, relay_weights={"r1": 4})
        objective = wave_place.Objective(self.layout, self.design, plan)
        self.assertEqual(objective.values[1, "r1", "setup"], 260)
        self.assertEqual(objective.values[1, "r1", "hold"], 15)
        self.assertEqual(objective.weights[1, "r1", "hold"], 4)
        self.assertEqual(objective.values[1, "r1", "tail"], 220)
        short = self.prepare(bounds=bounds, eval_width_ps=155)
        objective = wave_place.Objective(self.layout, self.design, short)
        self.assertEqual(objective.values[1, "r1", "tail"], 191)
        for bad in (dict(mapped_sha256="stale"), dict(bounds=bounds[::-1]),
                    dict(relay_weights={"unknown": 1}), dict(strength=0), dict(seed=False),
                    dict(eval_width_ps=40)):
            with self.assertRaises(ValueError):
                self.prepare(**bad)

    def test_shared_launch_and_direct_pulse_roots(self):
        terms = {(name, check): coeffs for _, name, check, coeffs in
                 wave_place.paths(self.layout, self.design, None)}
        setup = terms["r1", "setup"]
        self.assertGreater(setup["e0"], 0)
        self.assertGreater(setup["x"], 0)
        self.assertLess(setup["e1"], 0)
        self.assertNotIn("f0", setup)
        self.assertLess(terms["r1", "hold"]["f0"], 0)
        self.assertGreater(terms["r1", "clear"]["f0"], 0)
        self.assertGreater(self.layout.load_ff("e0", "r0"), 0)

    def test_legal_reproducible_moves(self):
        plan = self.prepare(seed=17)
        before = self.layout.positions.copy()
        objective = wave_place.Objective(self.layout, self.design, plan)
        score = objective.report()["score"]
        wave_place.optimize(self.layout, self.design, plan)
        objective.change(self.layout, self.layout.pins, commit=True)
        self.assertLess(objective.report()["score"], score)
        self.assertEqual(self.layout.positions["tap"], before["tap"])
        self.assertNotEqual(self.layout.positions, before)
        for name, (x, y) in self.layout.positions.items():
            self.assertEqual(y % 5400, 0)
            self.assertEqual(x % 500, 0)
            for other, (left, row) in self.layout.positions.items():
                if row == y and name != other and x > left:
                    self.assertGreaterEqual(x - left - self.layout.widths[other], 1000)
        second = wave_place.Layout(self.geometry, self.design)
        wave_place.optimize(second, self.design, plan)
        self.assertEqual(second.positions, self.layout.positions)


if __name__ == "__main__":
    unittest.main()
