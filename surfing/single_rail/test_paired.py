"""Exercise paired timing and schedule checks without running OpenSTA."""

from copy import deepcopy
import json
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.single_rail import pulse_schedule as pulses


def report():
    lines = ["Found 0 unannotated drivers.", "Found 0 partially unannotated drivers."]
    for mode in ("E", "FAST"):
        lines.append("mode " + mode)
        for name, data, enable in (
                ("a", (510, 1990), 160), ("b", (605, 1105), 50),
                ("c", (390, 1250) if mode == "E" else (290, 1310), 250),
                ("d", (490, 990) if mode == "E" else (300, 980), 70)):
            for pin, (early, late) in (("D", data), ("E", (enable, enable)), ("FAST", (100, 100))):
                # The 10 ps reported slew contributes 10 ps at each rail.
                key = name + "/" + pin
                lines.append(f"arrival {key} {early/1000} {late/1000} {early/1000} {late/1000}")
                lines.append(f"{key} ^ 0.01:0.01 v 0.01:0.01")
    return "\n".join(lines)


class PairedTest(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.design = Path(work.name) / "design.json"
        cells = [dict(type="pulse_relay", name=name, stage=i // 2) for i, name in enumerate("abcd")]
        self.design.write_text(json.dumps(dict(phases=["f0", "f1"], evaluates=["e0", "e1"], cells=cells)))
        self.options = dict(eval_width_ps=190, advance_ps=85, guard_ps=30)

    def estimate(self, output=None, **kwargs):
        with patch.object(pulses.subprocess, "run", return_value=CompletedProcess(
                [], 0, stdout=report() if output is None else output)) as sta:
            result = pulses.estimate(self.design, "tt.lib", "estimate.spef", **kwargs)
        self.assertEqual(sta.call_args.kwargs["env"]["SR_SPEF"], str(Path("estimate.spef").resolve()))
        return result

    def test_pair_before_taking_extrema(self):
        bounds = self.estimate()
        original = deepcopy(bounds)
        plan = pulses.choose(bounds, **self.options)
        legacy = pulses.choose(self.estimate(paired=False), **self.options)
        self.assertEqual(bounds, original)
        self.assertEqual(legacy["min_period_ps"], 2025)
        self.assertEqual(plan["min_period_ps"], 1845)
        self.assertEqual(plan["stages"][1]["min_delta_ps"], 1270)
        self.assertEqual(plan["eval_ps"], [1917, 3187])
        a, b = plan["stages"][0]["relays"]
        c, d = plan["stages"][1]["relays"]
        self.assertEqual((a["first_ps"], a["settled_ps"]), (500, 2000))
        self.assertEqual((c["first_ps"], c["settled_ps"]), (380, 1480))
        self.assertEqual((c["reset_first_ps"], c["reset_settled_ps"]), (330, 1620))
        self.assertEqual((c["eval_opening_ps"], c["eval_closing_ps"]), (240, 260))
        self.assertEqual(a["slack_ps"]["setup"], 37)
        self.assertEqual(a["slack_ps"]["hold"], 38)
        self.assertEqual(c["slack_ps"]["setup"], 0)
        self.assertEqual(c["slack_ps"]["hold"], 0)
        self.assertEqual(c["slack_ps"]["clear"], 285)
        self.assertEqual(d["slack_ps"]["setup"], 80)
        self.assertEqual(b["slack_ps"]["lead"], 5)
        self.assertEqual(plan, pulses.choose(plan["stages"], **self.options))
        with self.assertRaisesRegex(pulses.Infeasible, "period 1844"):
            pulses.choose(bounds, period_ps=1844, **self.options)

    def test_manual_offsets_report_signed_slacks(self):
        bounds = self.estimate()
        plan = pulses.choose(bounds, **self.options)
        plan["eval_ps"][1] -= 10
        first, second = pulses.slacks(bounds, plan)
        self.assertNotIn("clear", first[0]["slack_ps"])
        self.assertEqual(second[0]["name"], "c")
        self.assertEqual(second[0]["slack_ps"]["setup"], -10)
        self.assertEqual(second[0]["slack_ps"]["hold"], 10)
        self.assertEqual(second[0]["slack_ps"]["clear"], 275)

    def test_calibrated_width_requires_opt_in(self):
        bounds = self.estimate()
        with self.assertRaisesRegex(ValueError, "180 ps"):
            pulses.choose(bounds, eval_width_ps=155)
        fit = pulses.choose(bounds, eval_width_ps=155, calibrated=True)
        self.assertTrue(fit["calibrated"])
        self.assertEqual(fit["stages"][0]["min_eval_ps"], 135)
        for bad in (40, 155.5, True):
            with self.assertRaises(ValueError):
                pulses.choose(bounds, eval_width_ps=bad, calibrated=True)

    def test_leaf_widths_and_common_read(self):
        bounds = self.estimate()
        plan = pulses.choose(bounds, **self.options)
        last = plan["stages"][1]
        self.assertEqual(last["min_tail_ps"], 470 + 30 + 40 - 100)
        self.assertEqual(last["min_leaf_ps"], plan["widths_ps"][1] - 20)
        for key, value, pin in (("eval_fall_early_ps", 229, "E"), ("fall_early_ps", 79, "FAST")):
            with self.subTest(pin=pin):
                changed = deepcopy(bounds)
                changed[1]["relays"][0][key] = value
                with self.assertRaisesRegex(pulses.Infeasible, f"c/{pin}"):
                    pulses.choose(changed, **self.options)

    def test_reject_incomplete_timing(self):
        for missing in ("Found 0 unannotated drivers.", "Found 0 partially unannotated drivers."):
            with self.subTest(missing=missing), self.assertRaisesRegex(ValueError, "annotation"):
                self.estimate(report().replace(missing, ""))
        with self.assertRaisesRegex(ValueError, "c/FAST"):
            self.estimate(report().replace("c/FAST ^", "missing ^"))
        with self.assertRaisesRegex(ValueError, "every pulse bank"):
            pulses.choose([self.estimate()[0], self.estimate(paired=False)[1]])

    def test_slow_e_tree_keeps_root_offsets_nonnegative(self):
        bounds = []
        for name, data, clock in (("a", 30, 100), ("b", 210, 470)):
            row = dict(name=name, first_ps=data, settled_ps=data + 50,
                       reset_first_ps=data, reset_settled_ps=data + 90,
                       rise_late_ps=clock, fall_early_ps=clock,
                       eval_early_ps=clock, eval_late_ps=clock, eval_fall_early_ps=clock,
                       fast_opening_ps=clock - 20, fast_closing_ps=clock + 20,
                       eval_opening_ps=clock - 20, eval_closing_ps=clock + 20,
                       x_late_ps=clock + 100, reset_late_ps=clock + 100)
            bounds.append(dict(row, relays=[row]))
        plan = pulses.choose(bounds)
        self.assertEqual(plan["stages"][1]["min_delta_ps"], -160)
        self.assertGreaterEqual(min(plan["phases_ps"]), 0)
        for stage in plan["stages"]:
            self.assertGreaterEqual(min(stage["relays"][0]["slack_ps"].values()), 0)


if __name__ == "__main__":
    unittest.main()
