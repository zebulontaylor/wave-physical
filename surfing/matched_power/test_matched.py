"""Exercise signed energy, clock alignment, routes and the saved comparison."""

from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.matched_power import energy, measure, pipe
from surfing.readout import registered


class Intervals(unittest.TestCase):
    def test_linear_current_split(self):
        # Source current changes sign at 5 ps. Each boundary falls between
        # samples so splitting requires linear interpolation on both sides.
        source = dict(rise_ps=1, period_ps=2, stop_ps=18, words=[0]*8)
        t = [0, 4, 8, 12, 16, 18]
        row = energy.integrate(t, [5 - x for x in t], source)
        self.assertEqual(row["before_first_edge_pj"], -8.1)
        self.assertEqual(row["root_intervals_pj"], [-10.8, -3.6, 3.6, 10.8, 18, 25.2, 32.4, 39.6])
        self.assertEqual(row["tail_pj"], 22.5)
        self.assertEqual(row["total_pj"], 129.6)
        self.assertEqual(row["occupied_pj_per_cycle"], 18)
        self.assertEqual(row["occupied_changed_pj_per_cycle"], 14.4)
        self.assertEqual(row["burst_pj_per_tile"], 21.6)
        for bad in ([0, 4, 8, 12, 16, 19], [0, 8, 8, 12, 16, 18]):
            with self.assertRaises(ValueError):
                energy.integrate(bad, [5 - x for x in t], source)

    def test_data_glitch_and_clock(self):
        t = [0, 10, 20, 30, 40, 50, 60]
        data = [0, 0.8, 0, 1.8, 1.6, 1.8, 0]
        self.assertEqual(measure.full_slews(t, data), [6, 6])
        with self.assertRaisesRegex(ValueError, "clock crossing"):
            measure.check_clock(t, data, [0, 30])

    def test_bus_order(self):
        self.assertEqual(pipe.flat("rows[31] cols[0] sums[39]"), "ext31 ext32 out39")

    def test_liberty(self):
        spans = dict(data_slew=[10, 50], clock_slew=[10, 100])
        self.assertEqual(measure.budget("launch", spans),
                         dict(data_slew=50, clock_slew=100, setup=168, hold=38, high=325, low=350))
        with self.assertRaisesRegex(ValueError, "outside"):
            measure.budget("result", dict(spans, clock_slew=[10, 501]))

    @unittest.skipUnless(os.environ.get("SKY130HD"), "set SKY130HD for Liberty extraction")
    def test_extract(self):
        tables = json.loads((HERE / "launch-limits.json").read_bytes())
        self.assertEqual(measure.launch_tables(Path(os.environ["SKY130HD"]) / tables["file"]), tables)


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = json.loads((HERE / "results.json").read_bytes())

    def test_totals_and_counts(self):
        result = energy.check(HERE)
        self.assertEqual(result["occupied_root_indices"], [3, 4, 5])
        self.assertEqual(result["occupied_changed_root_indices"], [3, 4])
        projected = result["pipe2d_equal_rate_projection"]
        self.assertEqual(projected["lanes"], 4)
        self.assertEqual(projected["period_per_lane_ps"], 2496)
        self.assertAlmostEqual(projected["occupied_mw"], 4 * result["pipe2d"]["occupied_mw"] * 2385/2496,
                               delta=0.00001)
        self.assertEqual(result["tile624"]["total_pj"], registered.verify("registered-tile")["energy_pj"])
        self.assertEqual(self.rows["pipe2d"]["output"]["checks"],
                         dict(launch=512, midpoint=588, result=240))
        for name, count in (("pipe2d", 8), ("tile624", 9)):
            row = result[name]
            self.assertEqual(len(row["root_intervals_pj"]), count)
            self.assertGreater(row["peak_sample_mw"], row["occupied_mw"])
            self.assertAlmostEqual(row["burst_mean_mw"] * self.rows[name]["source"]["stop_ps"] / 1000,
                                   row["total_pj"], delta=0.00002)
            self.assertAlmostEqual(row["total_pj"], row["before_first_edge_pj"]
                                   + sum(row["root_intervals_pj"]) + row["tail_pj"], delta=6e-6)
            self.assertAlmostEqual(row["burst_pj_per_tile"] * 6, row["total_pj"], delta=4e-6)

    def test_reject_wrong_data_or_guard(self):
        a = deepcopy(self.rows["pipe2d"])
        a["output"]["words"][1] ^= 1
        with self.assertRaisesRegex(ValueError, "registered results"):
            measure.validate(a)
        a = deepcopy(self.rows["pipe2d"])
        a["output"]["banks"]["midpoint"]["margin_ps"]["setup"] += 1
        with self.assertRaisesRegex(ValueError, "timing for midpoint"):
            measure.validate(a)

    def test_reject_mismatched_experiment(self):
        control = self.rows["pipe2d"]
        for mismatch in (dict(output_load_ff=5), dict(data_offset_ps=-174), dict(step_ps=15)):
            with self.assertRaisesRegex(ValueError, "mismatch"):
                energy.comparison(HERE, dict(control, **mismatch), self.rows["tile624"])
        with self.assertRaisesRegex(ValueError, "changed current"):
            energy.replay(HERE, "pipe2d", dict(control, iv_sha256="0"*64))


if __name__ == "__main__":
    unittest.main()
