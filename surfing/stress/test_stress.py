"""Check the threshold overrides and rebuild timing from the archived edges."""

from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stress import run


class DeviceTest(unittest.TestCase):
    def test_spine_abs_threshold(self):
        shifts = run.overrides(0, 25, False)
        self.assertEqual(len(shifts), 48)
        self.assertEqual(shifts["@m.xfneg0.xn.mfet[delvto]"], .025)
        self.assertEqual(shifts["@m.xfclk12.xp.mfet[delvto]"], -.025)
        with self.assertRaises(ValueError):
            run.deck("tt", "bad", run.WORDS, False, 0, 25, False)

    def test_relay_split(self):
        uniform = run.overrides(25, 0, False)
        split = run.overrides(100, 0, True)
        self.assertEqual(len(uniform), 180)
        self.assertEqual(len(split), 84)
        self.assertLess(split.keys(), uniform.keys())
        for index, sign in [(1, 1), (2, -1), (3, -1)]:
            self.assertEqual(split[f"@m.xr6_{index}.xff.xtop.mfet[delvto]"], sign*.1)
        self.assertNotIn("@m.xr0_0.xtt.xbot.mfet[delvto]", split)
        self.assertNotIn("@m.xgen.xabt.xtop.mfet[delvto]", split)


class ArchiveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.events = json.loads((run.HERE / "edges.json").read_text())
        cls.saved = json.loads((run.HERE / "results.json").read_text())
        cls.trials = cls.saved["trials"]

    def test_rebuild(self):
        cases = list(run.cases())
        self.assertEqual(set(self.events), set(map(run.label, cases)))
        self.assertEqual(len(cases), len(self.events))
        self.assertEqual(self.saved, run.report(cases, self.events, self.saved["ngspice"]))

    def test_nominal_and_opposing(self):
        for corner in run.SETTINGS:
            for mode in ("on", "off"):
                ref = self.trials[f"{corner}_{mode}_all_0_0"]
                self.assertGreater(ref["root"]["margin_ps"], 0)
                self.assertEqual(ref["output_shift_ps"], [0, 0])
                for mv in (25, -25):
                    clock = -mv if mode == "on" else 0
                    row = self.trials[f"{corner}_{mode}_all_{mv}_{clock}"]
                    self.assertFalse(row["failures"])
                    self.assertEqual(row["root"]["sample_ps"], ref["root"]["sample_ps"])
                    self.assertEqual(row["root"]["missed_bits"], 0)
                    if clock:
                        self.assertTrue(all(dt*clock > 0 for dt in row["spine_change_pct"]))
                        self.assertGreater(row["next_half_adder_overlap_ps"], 0)
                    else:
                        self.assertTrue(all(dt*mv > 0 for dt in row["data_change_pct"]))

    def test_tt_data_response(self):
        for mv in (-25, 25):
            on = self.trials[f"tt_on_all_{mv}_0"]
            off = self.trials[f"tt_off_all_{mv}_0"]
            self.assertLess(max(map(abs, on["output_shift_ps"])), min(map(abs, off["output_shift_ps"])))
            self.assertGreater(on["root"]["margin_ps"], off["root"]["margin_ps"])

    def test_lost_sum_bit(self):
        for mv in (100, -100):
            on = self.trials[f"tt_on_split_{mv}_0"]
            off = self.trials[f"tt_off_split_{mv}_0"]
            self.assertFalse(on["failures"])
            self.assertIn("s1 has 0 events", off["failures"])
            self.assertIn("s2 has 4 events", off["failures"])
            self.assertNotIn("root", off)
            self.assertGreater(on["prop_cin_overlap_ps"][0], off["prop_cin_overlap_ps"][1])
        self.assertFalse(self.trials["tt_on_split_200_0"]["failures"])
        bad = self.trials["tt_off_split_200_0"]["failures"]
        self.assertEqual(sum("r6_1" in item and "peak" in item for item in bad), 4)

    def test_finer_step(self):
        saved = json.loads((run.HERE / "fine_results.json").read_text())
        traces = json.loads((run.HERE / "fine_edges.json").read_text())
        cases = list(run.refined_cases())
        self.assertEqual(set(traces), {run.label(case, True) for case in cases})
        self.assertEqual(saved, run.report(cases, traces, saved["ngspice"], True))
        self.assertEqual(saved["settings"]["tt"]["step"], 2)
        for case in cases:
            coarse = self.trials[run.label(case)]
            fine = saved["trials"][run.label(case, True)]
            self.assertEqual(fine["failures"], coarse["failures"])
            for a, b in zip(fine["prop_cin_overlap_ps"], coarse["prop_cin_overlap_ps"]):
                self.assertAlmostEqual(a, b, delta=1)
            if not fine["failures"]:
                self.assertAlmostEqual(fine["root"]["margin_ps"], coarse["root"]["margin_ps"], delta=1)
                at = coarse["root"]["sample_ps"]
                lo, hi = fine["root"]["window_ps"]
                self.assertAlmostEqual(min(at-lo, hi-at), coarse["root"]["margin_ps"], delta=1)

    def test_reject_bad_edges(self):
        for pin, kind in (("f9", "peak_v"), ("s0t", "rise_ps"), ("r4_1f", "fall_ps")):
            x = deepcopy(self.events["tt_on_all_0_0"])
            x[pin][kind][0] = 0
            _, errors = run.checked(("tt", True, 0, 0, False), x)
            self.assertTrue(errors, pin)
        x = deepcopy(self.events["tt_on_all_0_0"])
        x["s1t"], x["s1f"] = x["s1f"], x["s1t"]
        _, errors = run.checked(("tt", True, 0, 0, False), x)
        self.assertIn("s1 wrong rail at launch 0", errors)


if __name__ == "__main__":
    unittest.main()
