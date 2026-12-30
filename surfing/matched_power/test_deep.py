"""Exercise the deeper control's timing and energy checks."""

from copy import deepcopy
import os
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.matched_power import deep, deep_limits, deep_verify, measure
from surfing.readout import registered


class Timing(unittest.TestCase):
    def test_constraints(self):
        measured = dict(clock_slew=[10, 180], setup=[111], hold=[222], high=[333], low=[444])
        for d in (10, 100, 500):
            spans = dict(measured, data_slew=[10, d])
            self.assertEqual(deep_limits.timing(spans, "result"), measure.timing(spans, "result"))
        for d, budget in ((529.098, 372), (1500, 665)):
            row = deep_limits.timing(dict(measured, data_slew=[10, d]), "result")
            self.assertEqual(row["budget_ps"]["setup"], budget)
            self.assertEqual(row["margin_ps"]["setup"], 111-budget)
        for d in (1500.01, 9):
            with self.assertRaises(ValueError):
                deep_limits.timing(dict(measured, data_slew=[10, d]), "result")

    def test_intervals(self):
        # 1 A for a 2 ps cycle draws 3.6 pJ. Six useful launches
        # precede any captures, nine have three occupied cycles.
        for stress in (False, True):
            words = registered.operands("tile", stress=stress)
            stop = 2*(len(words)+deep.DEPTH)+3
            t = list(range(stop+1))
            src = dict(period_ps=2, rise_ps=1, words=words+[words[-1]]*6, stop_ps=stop)
            row = dict(source=src, samples=len(t))
            energy = deep_verify.supply(row, t, [-1]*len(t))
            self.assertEqual(energy["indexed_launch"]["mean_pj"], 3.6)
            self.assertEqual(energy["indexed_changed"]["indices"], [3, 4, 5] if stress else [3, 4])
            self.assertEqual(energy["capture"]["indices"], list(range(6, 6+len(words))))
            self.assertEqual(energy["burst_pj_per_tile"], round(1.8*stop/len(words), 6))
            if stress:
                self.assertEqual(energy["simultaneous"]["indices"], [6, 7, 8])
            else:
                self.assertIsNone(energy["simultaneous"])
            with self.assertRaises(ValueError):
                deep_verify.supply(row, t, [-1]*stop+[float("nan")])


class Measured(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.row = deep_verify.verify(HERE, "pipe6_1379")

    def test_guard_veto(self):
        self.assertFalse(self.row["passed"])
        self.assertLess(self.row["negative_slack_ps"]["m4"]["setup"], 0)
        self.assertEqual(len(self.row["output"]["unsettled_q"]), 3)
        self.assertIsNone(self.row["energy"]["simultaneous"])
        self.assertEqual(self.row["source"]["period_ps"], 1379)

    def test_tamper(self):
        for mutate in (
            lambda r: r["source"]["words"].reverse(),
            lambda r: r["output"]["words"].reverse(),
            lambda r: r["output"]["checks"].update(m5=30),
            lambda r: r["layout"].update(occupied_um2=0),
            lambda r: r["output"]["tightest_data"]["m4"]["setup"].update(available_ps=2000),
            lambda r: r["output"]["unsettled_q"][0].update(volts=[1.8, 1.8]),
        ):
            row = deepcopy(self.row)
            mutate(row)
            with self.assertRaises(ValueError):
                deep_verify.validate(row)

    @unittest.skipUnless(os.environ.get("SKY130HD") and deep.ROUTE.is_dir(),
                         "set SKY130HD and restore the trial to check placed area")
    def test_area(self):
        self.assertEqual(deep_verify.layout(Path(os.environ["SKY130HD"]), self.row["annotation"]["counts"]),
                         self.row["layout"])


if __name__ == "__main__":
    unittest.main()
