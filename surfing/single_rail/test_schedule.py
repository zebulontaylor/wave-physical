import unittest

from surfing.single_rail import pulse_schedule, schedule


class ScheduleTest(unittest.TestCase):
    def test_clock_skew_and_both_polarities(self):
        report = """
arrival l0/D 0.210 0.350 0.120 0.240
l0/D ^ 0.03:0.04 v 0.02:0.01
arrival l0/GATE 0.060 0.070 5.040 5.050
l0/GATE ^ 0.02:0.04 v 0.02:0.04
arrival l0/Q 0.220 0.340 0.210 0.320
l0/Q ^ 0.03:0.04 v 0.02:0.01
l0/GATE (high) 0.190 4.970 4.780 (MET)
constraint l0/D min rise -20
constraint l0/D min fall 30
constraint l0/D max rise 190
constraint l0/D max fall 42
"""
        bank = schedule._bank(["l0"], schedule._parse(report))
        self.assertEqual(bank["early_ps"], 120)
        self.assertEqual(bank["late_ps"], 350)
        self.assertEqual(bank["first_ps"], 110)
        self.assertEqual(bank["settled_ps"], 380)
        self.assertEqual(bank["min_high_ps"], 220)
        self.assertEqual(bank["min_leaf_ps"], 190)
        self.assertEqual(bank["q_late_ps"], 370)
        self.assertEqual(bank["opening_ps"], 30)
        self.assertEqual(bank["closing_ps"], 80)

    def test_common_window(self):
        bank = dict(early_ps=110, late_ps=800, first_ps=80, settled_ps=830,
                    opening_ps=70, closing_ps=140, fall_early_ps=90, fall_late_ps=120,
                    setup_ps=220, hold_ps=40, min_high_ps=200, q_late_ps=450)
        plan = schedule.choose([bank, bank])
        self.assertEqual(plan["width_ps"], 230)
        self.assertEqual(plan["period_ps"], 1110)
        self.assertEqual(plan["phases_ps"], [790, 1580])
        with self.assertRaisesRegex(ValueError, "period"):
            schedule.choose([bank], period_ps=1109)
        with self.assertRaisesRegex(ValueError, "width"):
            schedule.choose([bank], width_ps=229)

    def test_hold_and_setup_can_dominate(self):
        bank = dict(early_ps=110, late_ps=800, first_ps=80, settled_ps=830,
                    opening_ps=70, closing_ps=140, fall_early_ps=90, fall_late_ps=120,
                    setup_ps=380, hold_ps=100, min_high_ps=200, q_late_ps=450)
        plan = schedule.choose([bank])
        self.assertEqual(plan["phases_ps"], [890])
        self.assertEqual(plan["period_ps"], 1260)


class PulseScheduleTest(unittest.TestCase):
    def test_reset_and_next_word(self):
        bank = dict(settled_ps=900, first_ps=90, reset_first_ps=200,
                    reset_settled_ps=1100, rise_late_ps=200, fall_early_ps=190,
                    fast_opening_ps=150, fast_closing_ps=240,
                    eval_early_ps=180, eval_opening_ps=150, eval_closing_ps=230,
                    x_late_ps=400, reset_late_ps=500)
        bounds = [bank, bank, bank]
        plan = pulse_schedule.choose(bounds)
        period = plan["period_ps"]
        self.assertEqual(period, 1470)
        with self.assertRaisesRegex(ValueError, "period"):
            pulse_schedule.choose(bounds, period - 1)
        for trial in (plan, pulse_schedule.choose(bounds, period + 400)):
            previous_eval, previous_fall = 0, trial["period_ps"]
            for phase, width, evaluation in zip(trial["phases_ps"], trial["widths_ps"],
                                                trial["eval_ps"], strict=True):
                self.assertGreaterEqual(evaluation + 150 - 30, previous_eval + 900)
                self.assertLessEqual(evaluation + 200 + 230 + 30, previous_fall + 200)
                self.assertGreaterEqual(phase + trial["period_ps"] + 150, phase + width + 530)
                if previous_eval:
                    self.assertGreaterEqual(evaluation + 150 - 30,
                                            previous_fall - trial["period_ps"] + 1100)
                previous_eval, previous_fall = evaluation, phase + width


if __name__ == "__main__":
    unittest.main()
