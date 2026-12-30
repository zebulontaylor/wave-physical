"""Check the first pulse plan on a small kernel with direct relay paths."""

from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

from surfing.single_rail import generic_schedule, map as mapper, pulse_schedule, wire_estimate


def fixture():
    """A delayed and a direct data path share an E leaf."""
    row = dict(name="a", first_ps=20, settled_ps=120, reset_first_ps=20, reset_settled_ps=120,
               eval_early_ps=100, eval_late_ps=100, eval_fall_early_ps=90, eval_fall_late_ps=90,
               eval_opening_ps=0, eval_closing_ps=190, eval_rise_slew_ps=150, eval_fall_slew_ps=150,
               rise_early_ps=120, rise_late_ps=120, fall_early_ps=115, fall_late_ps=115,
               fast_opening_ps=80, fast_closing_ps=155, fast_rise_slew_ps=60, fast_fall_slew_ps=60,
               x_late_ps=300, reset_late_ps=270)
    bank = dict(row, relays=[row, dict(row, name="b", first_ps=-15, settled_ps=15)])
    bank["first_ps"] = -15
    return [bank]


class GenericScheduleTest(unittest.TestCase):
    def test_interpolate_probe(self):
        light = generic_schedule.relay_timing(5)
        heavy = generic_schedule.relay_timing(10)
        self.assertEqual(light[:4], (73.752, 87.074, 129.473, 110.821))
        self.assertEqual(heavy[:4], (95.455, 102.61, 189.509, 139.735))
        for a, b, mid in zip(light, heavy, generic_schedule.relay_timing(7.5), strict=True):
            self.assertAlmostEqual(mid, (a + b) / 2)
        for invalid in (-1, float("inf"), float("nan")):
            with self.assertRaises(ValueError):
                generic_schedule.relay_timing(invalid)

    def test_width_uses_leaf_slew_and_skew(self):
        bounds = fixture()
        original = deepcopy(bounds)
        plan = generic_schedule.choose(bounds)
        self.assertEqual(bounds, original)
        self.assertEqual(plan["eval_width_ps"], 240)
        self.assertEqual(plan["min_eval_high_90_ps"], 30)
        self.assertGreaterEqual(plan["min_eval_peak_ratio"], .9)
        self.assertEqual(plan["stages"][0]["min_eval_ps"], 220)
        self.assertEqual(generic_schedule.choose(plan["stages"]), plan)
        for row in plan["stages"][0]["relays"]:
            self.assertGreaterEqual(min(row["slack_ps"].values()), 0)
        with self.assertRaisesRegex(pulse_schedule.Infeasible, "startup floor"):
            generic_schedule.choose(bounds, eval_width_ps=239)
        trial = generic_schedule.choose(bounds, reserve_ps=60)
        self.assertEqual(trial["period_ps"], plan["min_period_ps"] + 60)
        self.assertEqual(trial["min_period_ps"], plan["min_period_ps"])
        for pin, key in (("E", "eval_fall_early_ps"), ("FAST", "fall_early_ps")):
            changed = deepcopy(bounds)
            changed[0]["relays"][1][key] -= 20
            with self.assertRaisesRegex(pulse_schedule.Infeasible, "b/" + pin):
                generic_schedule.choose(changed)

    def test_slow_fast_leaf_extends_high_time(self):
        bounds = fixture()
        row = bounds[0]["relays"][0]
        row.update(fast_rise_slew_ps=390, fast_fall_slew_ps=390,
                   fast_opening_ps=-140, fast_closing_ps=375)
        plan = generic_schedule.choose(bounds)
        # Five ps of skew, 520 ps to reach and leave 90%, and 30 ps of guard.
        self.assertGreaterEqual(plan["widths_ps"][0], 555)
        self.assertGreaterEqual(plan["min_fast_high_90_ps"], 30)
        self.assertEqual(plan["stages"][0]["relays"][0]["slack_ps"]["fast_rail"], 0)
        with self.assertRaises(pulse_schedule.Infeasible):
            generic_schedule.choose(bounds, period_ps=plan["min_period_ps"] - 1)

    def test_annotate_only_unused_inputs(self):
        design = dict(inputs=["i0", "i1"], unused_inputs=["i1"], cells=[dict(pins={"D": "i0"})])
        report = "Found 1 unannotated drivers.\n i1\nFound 0 partially unannotated drivers."
        pulse_schedule.check_annotation(report, design)
        for text in (report.replace("i1", "i0"), report.replace("Found 0", "Found 1"),
                     report.replace("i1", "i1\n i1")):
            with self.assertRaisesRegex(ValueError, "incomplete SPEF"):
                pulse_schedule.check_annotation(text, design)
        with self.assertRaisesRegex(ValueError, "connected"):
            pulse_schedule.check_annotation(report, dict(design, unused_inputs=["i0"]))

    @unittest.skipUnless(os.environ.get("SKY130HD") and shutil.which("sta"),
                         "requires SKY130HD and OpenSTA")
    def test_spef_loads_and_crossing(self):
        liberty = Path(os.environ["SKY130HD"]) / mapper.TT
        cells = []
        for stage, data, output in ((0, "i0", "q0"), (1, "q0", "o0")):
            fast, = mapper.buffer_tree(cells, stage, f"phase{stage}", 1)
            enable, = mapper.buffer_tree(cells, stage, f"eval{stage}", 1, "e")
            cells.append(dict(name=f"r{stage}", type=mapper.RELAY, stage=stage,
                              pins=dict(D=data, X=output, E=enable, FAST=fast)))
        design = dict(inputs=["i0"], outputs=["o0"], phases=["phase0", "phase1"],
                      evaluates=["eval0", "eval1"], cells=cells)
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path = folder / "design.json"
            path.write_text(json.dumps(design))
            spef = wire_estimate.write_spef(path, folder / "design.spef")
            design.update(inputs=["i0", "i1"], unused_inputs=["i1"])
            path.write_text(json.dumps(design))
            inputs = design["inputs"] + design["phases"] + design["evaluates"]
            (folder / "mapped.v").write_text(mapper.verilog("dot4_sr", inputs, design["outputs"], cells))
            ideal = generic_schedule.estimate(folder, liberty=liberty)
            routed = generic_schedule.estimate(folder, liberty=liberty, spef=spef)
        self.assertAlmostEqual(ideal[0]["x_load_ff"], 1.4)
        self.assertAlmostEqual(ideal[1]["x_load_ff"], 6)
        for before, after in zip(ideal, routed, strict=True):
            for key in ("x_load_ff", "eval_load_ff", "fast_load_ff", "eval_rise_slew_ps"):
                self.assertGreater(after[key], before[key])
        self.assertGreater(routed[1]["settled_ps"], routed[0]["eval_late_ps"])
        self.assertGreater(routed[1]["reset_settled_ps"], routed[0]["fall_late_ps"])
        plan = generic_schedule.choose(routed)
        self.assertEqual(plan["eval_width_ps"], 180)
        self.assertEqual(len(plan["phases_ps"]), 2)


if __name__ == "__main__":
    unittest.main()
