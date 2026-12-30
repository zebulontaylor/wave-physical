"""Check sample selection and sensor timing coverage without running STA."""

import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from pvt.taps import check


class TapTests(unittest.TestCase):
    def setUp(self):
        self.report = json.loads((HERE / "results.json").read_text())
        self.rows = self.report["corners"]

    def test_reference_and_extra_points(self):
        check.check(self.report)
        self.assertEqual(sum(r["decision"] == "request" for r in self.rows.values()), 13)
        for row in self.rows.values():
            for data in row["integrated"].values():
                self.assertEqual((data["decision"], data["clk_code"]), (row["decision"], row["clk_code"]))
        self.assertLess(self.rows["ss_n40C_1v28"]["integrated"]["0"]["controller"]["setup_ps"], 0)

    def test_noncomplementary_and_reversed_readings(self):
        for rise in range(4):
            for fall in range(4):
                result = check.decode(rise, fall, 3, 0)
                expected = {(3, 0): 1, (1, 2): 2, (0, 3): 3}.get((rise, fall))
                self.assertEqual(result["clk_code"], expected)
                self.assertEqual(result["decision"], "request" if expected else "fault")

    def test_indistinguishable_complete_probe_sequences(self):
        for name, far in (("tt_025C_1v80", 2), ("ss_n40C_1v76", 2), ("ss_n40C_1v60", 3)):
            row = self.rows[name]
            reading = check.sensor.guarded_reading(row["tap_bounds_ps"], row["pulse"]["min_period_ps"])
            self.assertEqual(reading["capture_cycles"], [1, far])
            self.assertEqual(row["clk_code"], 2)

    def test_uncertain_first_sample_is_not_a_fault(self):
        row = self.rows["ff_n40C_1v76"]
        self.assertEqual((row["nominal_rise"], row["nominal_fall"]), (3, 0))
        self.assertEqual((row["rise"], row["fall"], row["clk_code"]), (None, None, None))
        self.assertEqual((row["first_margin_ps"], row["decision"]), (-47, "unresolved"))

    def test_unused_fourth_capture_and_required_fifth(self):
        bounds = self.rows["ss_n40C_1v40"]["tap_bounds_ps"]
        bounds["sample1/D:rise"] = [39999, 40001]
        data = check.evaluate(bounds)
        self.assertLess(data["interior_margin_ps"], 0)
        self.assertEqual(data["clk_code"], 3)
        for required, decision in ((49905, "request"), (49906, "unresolved"), (55000, "fault")):
            bounds["sample1/D:rise"] = [required - 100, required]
            data = check.evaluate(bounds)
            self.assertEqual(data["decision"], decision)
            self.assertEqual(data["settled_margin_ps"], 49905 - required)
        self.assertEqual(check.decode(1, 2, 3, 2)["reason"], "fall_settle")

    def test_stale_timing_or_missing_coverage(self):
        for field, value in (("lib_sha256", "0"*64), ("clk_code", 1), ("integrated", {})):
            row = self.rows["ss_n40C_1v60"]
            old = row[field]
            row[field] = value
            with self.assertRaises(ValueError):
                check.check(self.report)
            row[field] = old
        row["endpoints"].pop()
        with self.assertRaises(ValueError):
            check.check(self.report)
