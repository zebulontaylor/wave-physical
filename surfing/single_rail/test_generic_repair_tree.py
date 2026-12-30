"""Check measured-window pulse repair on small synthetic relay banks."""

from copy import deepcopy
import os
from pathlib import Path
import unittest

from surfing.single_rail import generic_cost, generic_proof, generic_schedule, pulse_schedule, window_fit
from surfing.single_rail import generic_repair_tree as repair, map as mapper
from surfing.single_rail.test_generic_tree import depths, fixture


class RepairTest(unittest.TestCase):
    def test_undo_previous_leaf_skew_before_selecting_a_delayed_group(self):
        stage = dict(relays={"first": (800, 80), "last": (780, 20), "middle": (790, 70)})
        reference = dict(relays=[
            dict(name="first", eval_opening_ps=90, eval_closing_ps=120),
            dict(name="last", eval_opening_ps=210, eval_closing_ps=240),
            dict(name="middle", eval_opening_ps=90, eval_closing_ps=120)])
        order, delayed = next(repair._splits(stage, reference, 100, 1))
        self.assertEqual(order[-1], "last")
        self.assertEqual(delayed, {"last"})

    def test_reject_foreign_and_reserved_calibration(self):
        design = fixture(5)
        source = dict(source="fit1", traces={"training": {}, "fresh": {}},
                      route_sha256=design["sha256"])
        for change in (dict(traces={"training": {}, "fresh": {}, "holdout": {}}),
                       dict(traces={"training": {}}), dict(traces={"fresh": {}}),
                       dict(source="seed"), dict(source="fit4"),
                       dict(route_sha256={"mapped.v": "other"})):
            with self.assertRaises(ValueError):
                list(repair.variants(design, liberty=None, target_ps=900,
                                     fitted=dict(calibration=dict(source, **change))))

    def test_pulse_loss_must_leave_a_measured_high_interval(self):
        fitted = dict(guard_ps=30, calibration=dict(step_ps=5),
                      stages=[dict(measured_min_e_high_90_ps=12)])
        plan = dict(eval_width_ps=150, widths_ps=[400])
        row = dict(name="relay", eval_late_ps=120, eval_fall_early_ps=120,
                   rise_late_ps=120, fall_early_ps=120,
                   eval_rise_slew_ps=60, eval_fall_slew_ps=60,
                   fast_rise_slew_ps=60, fast_fall_slew_ps=60)
        parent = [dict(relays=[row])]
        self.assertTrue(repair._rails(fitted, plan, parent, parent))
        # The modified E pulse still crosses half supply, but the extra
        # slew can consume the entire measured interval above 90%.
        child = [dict(relays=[dict(row, eval_rise_slew_ps=80)])]
        self.assertFalse(repair._rails(fitted, plan, parent, child))
        child = [dict(relays=[dict(row, fast_rise_slew_ps=600)])]
        self.assertFalse(repair._rails(fitted, plan, parent, child))


class LibraryRepairTest(unittest.TestCase):
    def setUp(self):
        self.liberty = Path(os.getenv("SKY130HD", generic_cost.route.OPENROAD / "test/sky130hd")) / mapper.TT
        if not self.liberty.is_file():
            self.skipTest("requires the TT library")
        self.design = fixture(5, stages=2)
        self.bounds = generic_cost.timing(self.design, liberty=self.liberty)
        width = generic_schedule.choose(self.bounds)["eval_width_ps"]
        source = dict(source="fit3", traces={"training": {}, "fresh": {}},
                      step_ps=5, source_eval_width_ps=width, source_leads_ps=[70, 70],
                      route_sha256=self.design["sha256"])
        banks = []
        for stage, bank in enumerate(self.bounds):
            rows = bank["relays"]
            pins = {r["name"]: (350, 50) if stage else (780, 10) for r in rows}
            if not stage:
                pins[rows[-1]["name"]] = (940, -120)
            banks.append(dict(
                relays=pins, advance_ps=70, lead_floor_ps=40, trail_ps=width + 15,
                fast_opening_ps=bank["fast_opening_ps"], fast_closing_ps=bank["fast_closing_ps"],
                eval_opening_ps=bank["eval_opening_ps"], eval_closing_ps=bank["eval_closing_ps"],
                fall_ps=bank["fall_early_ps"], last_fast_fall_ps=bank["fall_late_ps"],
                last_eval_open_ps=max(r["eval_opening_ps"] for r in rows),
                fast_width_delta_ps=min(r["fall_early_ps"] - r["rise_late_ps"] for r in rows),
                eval_width_delta_ps=min(r["eval_fall_early_ps"] - r["eval_late_ps"] for r in rows),
                measured_max_x_ps=bank["x_late_ps"], measured_max_reset_ps=bank["reset_late_ps"],
                measured_min_e_high_90_ps=width - max(pulse_schedule._rail_loss(r, "eval") for r in rows)))
        self.fit = window_fit._solve(banks, source, None, width, "auto", 0)

    def test_measured_skew_improves_the_target_and_preserves_other_roots(self):
        design, fitted = deepcopy(self.design), deepcopy(self.fit)
        options = dict(repair.variants(self.design, liberty=self.liberty, target_ps=900, fitted=self.fit))
        child = next(iter(options.values()))
        self.assertEqual((self.design, self.fit), (design, fitted))
        generic_proof.check(child)
        self.assertNotIn("mapped.v", child["sha256"])
        for cell in design["cells"]:
            if cell["stage"] == 1 or cell["name"].startswith("g"):
                self.assertIn(cell, child["cells"])
        self.assertEqual({name for name, depth in depths(child, "E").items() if depth > 1},
                         {"relay_0_4"})
        bounds = generic_cost.timing(child, liberty=self.liberty)
        result = window_fit.project(self.fit, bounds, reference=self.bounds, lead_ps="auto")
        self.assertLess(result["min_period_ps"], 900)
        self.assertTrue(any(max(depths(candidate, "FAST").values()) > 1
                            for candidate in options.values()))

    def test_target_and_limit_gate_repair(self):
        kwargs = dict(design=self.design, liberty=self.liberty, fitted=self.fit)
        self.assertFalse(list(repair.variants(**kwargs, target_ps=self.fit["min_period_ps"])))
        self.assertFalse(list(repair.variants(**kwargs, target_ps=900, limit=0)))
        self.assertEqual(len(list(repair.variants(**kwargs, target_ps=900, limit=1))), 1)
        with self.assertRaises(ValueError):
            list(repair.variants(**kwargs, target_ps=0))

    def test_all_calibration_fits_produce_the_same_edits_for_identical_windows(self):
        kwargs = dict(design=self.design, liberty=self.liberty, target_ps=900)
        expected = list(repair.variants(**kwargs, fitted=self.fit))
        self.assertTrue(expected)
        for source in ("fit1", "fit2"):
            fitted = deepcopy(self.fit)
            fitted["calibration"]["source"] = source
            self.assertEqual(list(repair.variants(**kwargs, fitted=fitted)), expected)


if __name__ == "__main__":
    unittest.main()
