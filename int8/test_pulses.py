"""Exercise pulse timing with one synthetic relay in each bank."""

import unittest

from int8 import pulses


def fit(period):
    launch = dict(q_early_ps=1300, q_late_ps=1500, rise_early_ps=1500, fall_early_ps=1300,
                  q_rise_slew_ps=300, q_fall_slew_ps=150)
    capture = dict(pin="ff/D", clock_early_ps=950, clock_late_ps=960, setup_ps=80, hold_ps=40,
                   first_ps=40, settled_ps=450, reset_first_ps=50, reset_settled_ps=400)
    common = dict(eval_early_ps=150, eval_late_ps=151, eval_fall_early_ps=155,
                  eval_fall_late_ps=156, eval_opening_ps=100, eval_closing_ps=200,
                  eval_rise_slew_ps=75, eval_fall_slew_ps=66,
                  rise_early_ps=179, rise_late_ps=180, fall_early_ps=175, fall_late_ps=176,
                  fast_opening_ps=100, fast_closing_ps=236, fast_rise_slew_ps=120,
                  fast_fall_slew_ps=90)
    first = dict(common, name="internal", launch_q=["q"], first_ps=2010, settled_ps=4400)
    last = dict(common, name="product", capture=capture, first_ps=110, settled_ps=2200,
                reset_first_ps=130, reset_settled_ps=2100)
    banks = [dict(relays=[row], x_late_ps=450, reset_late_ps=380) for row in (first, last)]
    return pulses.choose(banks, {"q": launch}, {"min_period_ps": 1200}, period)


class PulseTests(unittest.TestCase):
    def test_two_cycle_floor(self):
        # The earliest two E rises are 4350 and 6480 ps. Product setup
        # requires 450 + 80 + 50 ps after E1, and CTS adds 950 ps.
        boundary = (6480 + 450 + 80 + 50 - 950) // 2
        plan = fit(boundary)
        self.assertTrue(plan["passed"])
        self.assertEqual(plan["min_period_ps"], boundary)
        self.assertEqual(plan["eval_ps"], [4350, 6480])
        self.assertEqual(pulses.check(plan)["product"]["capture_setup"], 0)
        rejected = fit(boundary - 1)
        self.assertFalse(rejected["passed"])
        self.assertIn("product/capture_setup", rejected["critical_checks"])

    def test_reset_before_hold(self):
        plan = fit(7000)
        self.assertTrue(plan["require_q_hold"])
        slack = pulses.check(plan)["product"]["capture_hold"]
        self.assertEqual(slack, 200)
        plan["widths_ps"][1] -= slack + 1
        with self.assertRaisesRegex(ValueError, "product/capture_hold"):
            pulses.check(plan)

    def test_missing_clock_margin(self):
        plan = fit(7000)
        plan["clock_uncertainty_ps"] = 0
        with self.assertRaisesRegex(ValueError, "uncertainty"):
            pulses.check(plan)
