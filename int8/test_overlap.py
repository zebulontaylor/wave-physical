"""Check capture placement and the routed two-bank period bounds offline."""

import json
from pathlib import Path
import tarfile
import unittest

from int8 import overlap, pulses
from int8.test_pulses import fit


class OverlapTests(unittest.TestCase):
    def test_routed_sliced(self):
        archive = Path(__file__).resolve().parents[2] / "wave-lab/reports/int8/sliced/evidence.tar.xz"
        with tarfile.open(archive) as saved:
            plan = json.load(saved.extractfile("surf/pulses.json"))
        result = overlap.analyze(plan)
        json.dumps(result, allow_nan=False)
        self.assertFalse(result["target_possible"])
        self.assertEqual(result["intrinsic"]["min_period_ps"], 2755)
        self.assertEqual(result["arbitrary_capture"]["min_period_ps"], 2755)
        self.assertEqual(result["arbitrary_capture"]["worst_deficit_ps"], 1155)
        fixed = result["fixed"]
        self.assertEqual(fixed["1"]["min_period_ps"], 5801)
        self.assertEqual(fixed["2"]["min_period_ps"], plan["min_period_ps"])
        self.assertFalse(fixed["3"]["feasible"])
        self.assertTrue(fixed["3"]["impossible_checks"])
        self.assertFalse(fixed["4"]["feasible"])
        self.assertTrue(fixed["4"]["max_period_checks"])
        for case in fixed.values():
            self.assertFalse(case["target_possible"])
            witness = case["witness"]
            self.assertEqual(case["worst_deficit_ps"],
                             witness["delay_ps"] + 1600 * witness["period_coefficient"])

    def test_free_capture_between_edges(self):
        plan = fit(7000)
        result = overlap.analyze(plan, 2910)
        self.assertTrue(result["target_possible"])
        self.assertFalse(any(row["target_possible"] for row in result["fixed"].values()))
        self.assertFalse(overlap.analyze(plan, 2909)["target_possible"])
        for target in (3054, 3055, 7000):
            fixed = overlap.analyze(plan, target)["fixed"]["2"]
            self.assertEqual(fixed["target_possible"], fit(target)["passed"])
            self.assertEqual(fixed["min_period_ps"], plan["min_period_ps"])

    def test_free_capture_keeps_receiver_checks(self):
        plan = fit(7000)
        capture = plan["stages"][1]["relays"][0]["capture"]
        capture["settled_ps"] += 3400
        result = overlap.analyze(plan, 2910)
        self.assertTrue(result["intrinsic"]["target_possible"])
        self.assertFalse(result["target_possible"])
        self.assertIn("product/capture_setup", result["arbitrary_capture"]["critical_checks"])
        # A common receiver latency shift can be undone by the free offset.
        capture["clock_early_ps"] += 300
        capture["clock_late_ps"] += 300
        shifted = overlap.analyze(plan, 2910)
        self.assertEqual(shifted["arbitrary_capture"], result["arbitrary_capture"])
        self.assertNotEqual(shifted["fixed"]["2"], result["fixed"]["2"])

    def test_rounding_and_upper_limit(self):
        bounds = [pulses.Bound("D", "setup", "clk", "clk", 11, -2),
                  pulses.Bound("D", "hold", "clk", "clk", -15, 2)]
        for target in (5, 6, 7, 8):
            row = overlap._interval(bounds, target)
            self.assertEqual((row["min_period_ps"], row["max_period_ps"]), (6, 7))
            self.assertEqual(row["target_possible"], 6 <= target <= 7)
        self.assertEqual(row["witness"]["checks"], ["D/hold"])

    def test_invalid_inputs(self):
        plan = fit(7000)
        with self.assertRaises(ValueError):
            overlap.analyze(plan, 0)
        plan["guard_ps"] = 0
        with self.assertRaises(ValueError):
            overlap.analyze(plan)
