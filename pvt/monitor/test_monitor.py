"""Aperture boundaries, exclusions and archived routed coverage."""

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from pvt.monitor import check


def paths(time):
    return [dict(name=pin, early_ps=time, late_ps=time, setup_ps=50, hold_ps=-20)
            for pin in check.PINS]


class MonitorTests(unittest.TestCase):
    def test_earliest_setup_and_signed_hold(self):
        self.assertEqual(check.evaluate(paths(9915), 500)["guarded_margin_ps"], 0)
        self.assertEqual(check.evaluate(paths(10015), 500)["guarded_margin_ps"], 0)
        for t in (9916, 10014):
            with self.assertRaisesRegex(ValueError, "aperture"):
                check.evaluate(paths(t), 500)

    def test_late_tap_and_accumulated_reference_error(self):
        latest = 10 * 9985 - 50 - 20
        self.assertEqual(check.evaluate(paths(latest), 9980)["capture_cycles"], [10] * 4)
        with self.assertRaisesRegex(ValueError, "settle"):
            check.evaluate(paths(latest + 1), 500)
        with self.assertRaisesRegex(ValueError, "pulse"):
            check.evaluate(paths(latest), 9981)

    def test_direction_and_order(self):
        rows = paths(3000)
        rows[1] = paths(15000)[1]
        with self.assertRaisesRegex(ValueError, "disagree"):
            check.evaluate(rows, 500)
        rows[0] = paths(15000)[0]
        with self.assertRaisesRegex(ValueError, "order"):
            check.evaluate(rows, 500)
        with self.assertRaisesRegex(ValueError, "rising and falling"):
            check.evaluate(rows[1:], 500)

    def test_additional_shift_is_separate(self):
        reading = check.evaluate(paths(9900), 500)
        self.assertEqual(reading["guarded_margin_ps"], 15)
        self.assertEqual(reading["margin_1pct_fs"], -84000)
        self.assertEqual(reading["max_shift_ppm"], 15 * 1000000 // 9900)

    def test_routed_sensors(self):
        cases = [("bounds.json", 9, 2148), ("tap4.json", 8, 10955),
                 ("mixed4.json", 10, 10091), ("mixed4r.json", 11, 6265)]
        for filename, bins, limit in cases:
            report = json.loads((check.HERE / filename).read_text())
            check.check(report)
            rows = [row for row in report["corners"].values() if row["in_range"]]
            observed = {tuple(row["capture_cycles"]) for row in rows}
            self.assertEqual((len(rows), len(observed)), (14, bins))
            self.assertEqual(min(row["max_shift_ppm"] for row in rows), limit)
            controls = {tuple(row["capture_cycles"]) for row in report["corners"].values()
                        if not row["in_range"]}
            self.assertEqual(len(controls), 2)
            self.assertTrue(controls.isdisjoint(observed))

    def test_mixed_taps_separate_conflicting_periods(self):
        for filename, cold_index in [("mixed4.json", 3), ("mixed4r.json", 4)]:
            rows = json.loads((check.HERE / filename).read_text())["corners"]
            self.assertEqual(rows["ff_n40C_1v65"]["capture_cycles"], [1, 2, 2, 2])
            self.assertEqual(rows["tt_025C_1v80"]["capture_cycles"], [2, 2, 2, 2])
            self.assertEqual(rows["ss_100C_1v60"]["capture_cycles"], [3, 3, 3, 3])
            self.assertEqual(rows["ss_n40C_1v60"]["capture_cycles"], [3, 3, 3, cold_index])

    def test_malformed_evidence(self):
        for field in ("capture_cycles", "annotation", "io", "pulse"):
            report = json.loads((check.HERE / "bounds.json").read_text())
            row = report["corners"]["ss_n40C_1v44"]
            key = {"capture_cycles": 3, "annotation": "wires",
                   "io": "probe_min_ps", "pulse": "checks"}[field]
            row[field][key] += 10000
            with self.assertRaises(ValueError):
                check.check(report)
