"""Exercise the saved delay-line measurements without EDA tools."""

import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from sensor import check


class SensorTests(unittest.TestCase):
    def setUp(self):
        self.report = json.loads((HERE / "results.json").read_text())
        self.corners = self.report["corners"]

    def test_routed_protocol(self):
        check.check(self.report)
        check.check(json.loads(json.dumps(self.report, sort_keys=True)))
        for tag, code, indices in (("ff", 3, [1, 1]), ("tt", 1, [1, 2]), ("ss", 0, [2, 5])):
            self.assertEqual(self.corners[tag]["code"], code)
            self.assertEqual(self.corners[tag]["capture_cycles"], indices)

    def test_boundaries(self):
        for row in self.corners.values():
            low, high = row["min_reference_ps"], row["max_reference_ps"]
            for period in (low, high or 20000):
                result = check.classify(row["endpoints"], row["pulse_min_period_ps"], period)
                self.assertEqual(result["capture_cycles"], row["capture_cycles"])
            outside = [low - 1]
            if high is not None:
                outside.append(high + 1)
            for period in outside:
                with self.assertRaises(ValueError):
                    check.classify(row["endpoints"], row["pulse_min_period_ps"], period)

    def test_late_missed_aperture(self):
        # The first reading is still 00, but the edge at 40 ns is unsafe.
        pins = self.corners["ss"]["endpoints"]
        pins[2].update(early_ps=39999, late_ps=40001, hold_ps=0)
        with self.assertRaisesRegex(ValueError, "aperture"):
            check.classify(pins, 3000)

    def test_requires_both_directions_and_full_settle(self):
        pins = self.corners["ss"]["endpoints"]
        pins[2].update(early_ps=55000, late_ps=55001)
        with self.assertRaisesRegex(ValueError, "disagree"):
            check.classify(pins, 3000)
        pins[3].update(early_ps=55000, late_ps=55001)
        with self.assertRaisesRegex(ValueError, "settled"):
            check.classify(pins, 3000)

    def test_rejects_missing_or_repeated_taps(self):
        pins = self.corners["tt"]["endpoints"]
        for incomplete in (pins[:-1], pins + [pins[0]], pins[:3] + [pins[1]]):
            with self.assertRaises(ValueError):
                check.classify(incomplete, 1000)

    def test_rejects_bad_clock_and_reversed_chain(self):
        pins = self.corners["tt"]["endpoints"]
        with self.assertRaisesRegex(ValueError, "pulse"):
            check.classify(pins, 10001)
        for row in pins:
            row["name"] = row["name"].translate(str.maketrans("01", "10"))
        with self.assertRaisesRegex(ValueError, "far tap"):
            check.classify(pins, 1000)

    def test_rejects_stale_evidence(self):
        self.corners["tt"]["code"] = 0
        with self.assertRaisesRegex(ValueError, "code"):
            check.check(self.report)
        self.corners["tt"]["code"] = 1
        self.corners["ff"]["internal"][0]["early_ps"] += 1
        with self.assertRaisesRegex(ValueError, "timing"):
            check.check(self.report)

    def test_rejects_partial_coverage(self):
        self.report["annotation"]["ss"]["cell_arcs"] -= 1
        with self.assertRaisesRegex(ValueError, "annotation"):
            check.check(self.report)
        self.report["annotation"]["ss"]["cell_arcs"] += 1
        self.corners["ss"]["pulse"]["checks"] -= 1
        with self.assertRaisesRegex(ValueError, "pulse"):
            check.check(self.report)

    def test_joint_route(self):
        data = json.loads((HERE / "integrated.json").read_text())
        check.check_integrated(data)
        for tag, cases in data["corners"].items():
            for row in cases.values():
                self.assertEqual(row["sensor"]["capture_cycles"], self.corners[tag]["capture_cycles"])
        data["corners"]["ff"]["5"]["taps"]["hold_ps"] = -1
        with self.assertRaisesRegex(ValueError, "hold"):
            check.check_integrated(data)

    def test_guards_apply_to_every_interval(self):
        data = json.loads((HERE / "integrated.json").read_text())
        row = data["corners"]["ss"]["5"]
        bounds = row["tap_bounds_ps"]
        # 50 ns just meets setup, but five short periods do not.
        bounds["sample1/D:fall"][1] = 49980
        self.assertEqual(check.sample_edges(bounds, 3221)["margin_ps"], 0)
        with self.assertRaises(ValueError):
            check.guarded_reading(bounds, 3221)
        with self.assertRaisesRegex(ValueError, "half-cycle"):
            check.guarded_reading(bounds, 9981)


if __name__ == "__main__":
    unittest.main()
