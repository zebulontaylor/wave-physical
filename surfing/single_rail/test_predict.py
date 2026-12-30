"""Check event timing, aperture projection and calibration inputs."""

import os
from pathlib import Path
import unittest

from surfing.single_rail import predict


class FixedDelay:
    def delay(self, kind, pin, src, out, slew, load):
        return load, slew


class PredictTest(unittest.TestCase):
    def test_bilinear_lookup(self):
        table = predict._table('"0.01, 0.03" "0.001, 0.005" "0.02, 0.04" "0.04, 0.08"')
        self.assertEqual(predict._interpolate(table, 20, 3), 45)
        self.assertEqual(predict._interpolate(table, 10, 1), 20)
        self.assertEqual(predict._interpolate(table, 30, 5), 80)

    def test_pulse_survives_across_launch(self):
        cell = dict(name="g", type="inv_1", pins=dict(A="a", Y="out"))
        signal = predict.Signal(0, [predict.Edge(t, bit, 10, ("a",))
                                    for t, bit in ((90, 1), (120, 0), (180, 1), (190, 0))])
        result = predict.propagate(cell, {"a": signal}, FixedDelay(), 20)
        self.assertEqual(result.initial, 1)
        self.assertEqual([(e.time, e.bit, e.path) for e in result.edges],
                         [(110, 0, ("a", "g/A")), (140, 1, ("a", "g/A"))])
        self.assertEqual(predict._window(result, 0, 115), tuple(result.edges))

    def test_repeated_ones_reset(self):
        e = (10, 20, 30, 40)
        x = predict._relay_signal("r", [1, 1, 0], 1000, 700, e, e, (60, 80, 10, 20))
        self.assertEqual([(edge.time, edge.bit) for edge in x.edges],
                         [(80, 1), (810, 0), (1080, 1), (1810, 0)])
        self.assertEqual([(edge.launch, edge.source_bit) for edge in x.edges],
                         [(0, 1), (0, 0), (1, 1), (1, 0)])

    def test_pin_load_changes_preceding_gate(self):
        design = dict(cells=[dict(name="g", type="inv_1", pins=dict(A="a", Y="y")),
                             dict(name="r", type="pulse_relay", pins=dict(D="y", E="e", FAST="f", X="q"))],
                      outputs=["q"])
        lib = FixedDelay()
        lib.caps = {("inv_1", "A"): 2}
        loads = predict._loads(design, lib, {"a": 1, "y": 3})
        self.assertEqual(loads["a"], 3)
        self.assertEqual(loads["y"], 4.4)
        self.assertEqual(loads["q"], 6)
        lib.caps["inv_1", "A"] = 4
        self.assertEqual(predict._loads(design, lib, {"a": 1, "y": 3})["a"], 5)

    def test_holdout_path_rejected(self):
        with self.assertRaisesRegex(ValueError, "holdout"):
            predict.Predictor(Path("variant"), Path("trial/holdout"))

    def test_observed_periods(self):
        root = Path(__file__).resolve().parents[2] / "build/surfing/p15_split"
        liberty = Path(os.environ.get("SKY130HD", predict.OPENROAD / "test/sky130hd")) / predict.mapper.TT
        if not liberty.is_file() or not (root / "p1270/training/trace.raw").is_file():
            self.skipTest("requires the TT library and saved P24 calibration traces")
        model = predict.Predictor(root / "carry5", root / "p1270", liberty)
        base = model.score(model.design)
        self.assertEqual([row["period_ps"] for row in base], [1230.389, 1125.146])
        self.assertEqual([row["setup"].relay for row in base], ["l0_259", "l1_43"])
        self.assertEqual([row["hold"].relay for row in base], ["l0_169", "l1_42"])
        narrow = model.score(model.design, 138)
        self.assertEqual([row["period_ps"] for row in narrow], [1213.389, 1108.146])
        self.assertEqual({x.role for x in model.measured.values()}, {"training", "fresh", "challenge"})
        self.assertEqual(sum(len(words) for words in model.words.values()), 26)


if __name__ == "__main__":
    unittest.main()
