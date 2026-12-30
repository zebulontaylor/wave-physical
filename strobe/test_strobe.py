"""Exercise the archived strobe and SDF timing contracts offline."""

import json
import unittest

from strobe.check import EDGES, HERE, PORTS, check
from strobe.sdf import edges


class StrobeTests(unittest.TestCase):
    def setUp(self):
        self.report = json.loads((HERE / "results.json").read_text())

    def test_measured_settings(self):
        check(self.report)
        for result in self.report["corners"].values():
            self.assertLessEqual(abs(result["codes"][0]["phase_ps"]), 20)

    def test_invalid_phase_duty_and_tap_order(self):
        rows = self.report["corners"]["tt"]["codes"]
        for field in ("phase_ps", "min_low_ps", "launch_rise_ps", "code"):
            with self.subTest(field=field):
                rows[1][field] += 1
                with self.assertRaises(ValueError):
                    check(self.report)
                rows[1][field] -= 1
        rows[4], rows[5] = rows[5], rows[4]
        rows[4]["code"], rows[5]["code"] = 4, 5
        with self.assertRaisesRegex(ValueError, "unordered"):
            check(self.report)

    def test_sdf_edge_tolerance_and_pulse_checks(self):
        sdf = json.loads((HERE / "sdf.json").read_text())
        tolerance_ps = dict(tt=3, ff=7, ss=45)
        for tag, result in self.report["corners"].items():
            for row, trace in zip(result["codes"], sdf["corners"][tag]["codes"], strict=True):
                self.assertEqual(trace["code"], row["code"])
                self.assertEqual(trace["phase_fs"], trace["capture_rise_fs"] - trace["launch_rise_fs"])
                for port in PORTS:
                    for edge in EDGES:
                        name = f"{port}_{edge}"
                        error = trace[name + "_fs"] - 1000 * row[name + "_ps"]
                        self.assertLessEqual(abs(error), 1000 * tolerance_ps[tag])
                    stretch = trace[f"{port}_fall_fs"] - trace[f"{port}_rise_fs"]
                    self.assertGreaterEqual(trace["min_high_fs"] + stretch, 1000 * row[f"{port}_min_high_ps"])
                    self.assertGreaterEqual(trace["min_low_fs"] - stretch, 1000 * row[f"{port}_min_low_ps"])

    def test_inverted_mux_edges(self):
        # Two inverting muxes restore the clock. Rise delay uses the first
        # mux's falling arc and the second mux's rising arc.
        wires = {"launch_clk": ("launch/X", (0, 0)), "launch/A": ("clk", (0, 0)),
                 "capture_clk": ("b/Y", (0, 0)), "b/A0": ("a/Y", (0, 0)),
                 "a/A1": ("clk", (0, 0)), "a/S": ("code[0]", (0, 0)), "b/S": ("code[1]", (0, 0))}
        arcs = {("launch", "A", "X"): (5, 5), ("a", "A1", "Y"): (100, 50), ("b", "A0", "Y"): (10, 20)}
        row = dict(code=1, launch_min_high_ps=0, launch_min_low_ps=0,
                   capture_min_high_ps=0, capture_min_low_ps=0)
        trace = edges(wires, arcs, row)
        self.assertEqual((trace["capture_rise_fs"], trace["capture_fall_fs"]), (60, 120))
        self.assertEqual((trace["min_high_fs"], trace["min_low_fs"]), (51, 101))


if __name__ == "__main__":
    unittest.main()
