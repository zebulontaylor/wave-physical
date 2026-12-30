"""Check model coverage, skew clipping and connected arithmetic evidence offline."""

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fitted import fit, limit, refine, verify


class SkewTest(unittest.TestCase):
    def test_majority_lag(self):
        rows = {}
        for bits, delay in (("111",40),("110",60)):
            rows["smaj",bits,2] = dict(phase_ps=[-1,1],delay_ps=[delay]*2,width_ps=[100]*2)
        for lag,expected in ((0,40),(15,50),(60,60)):
            args = [(0,100,"1"),(0,100,"1"),(lag,100,"1")]
            result = refine.estimate(rows,dict(lag_fraction=.5),"smaj",args,0,2,0)
            self.assertEqual(result,(expected,100,"1"))

    def test_pin_order_and_clipping(self):
        row = dict(phase_ps=[0, 50], delay_ps=[60, 50], width_ps=[110, 130],
                   skew_limit_ps=20, delay_per_ps=[-.2, -.1], width_per_ps=[.1, .2],
                   unassisted_ps=80, unassisted_width_ps=110)
        self.assertEqual(fit.predict(row, 25, 0, 100), [51, 122])
        self.assertEqual(fit.predict(row, 25, 1, 10), [54, 122])
        self.assertEqual(fit.predict(row, -1, 0, 10), [78, 111])
        self.assertEqual(fit.predict(row, None, 1, 10), [79, 112])

    def test_majority(self):
        args = [(90, 120, "0"), (80, 120, "1"), (100, 120, "0")]
        self.assertEqual(verify.gate_event("smaj", args, 75),
                         ("010", "0", 100, 25, 0, 10, 2))
        args[1] = (80, 120, "0")
        self.assertEqual(verify.gate_event("smaj", args, 75),
                         ("000", "0", 90, 15, 1, 10, 0))

    def test_wrong_rail_overlap(self):
        traces = {"t":[0, 1, 1, 0, 0], "f":[0, 0, 1, 1, 0]}
        with self.assertRaisesRegex(ValueError, "overlapping"):
            verify.pulses([0, 1, 2, 3, 4], traces, ["t","f"], 1, 2)


class RecordedTest(unittest.TestCase):
    def check_sources(self, data):
        for name, sha in data["source_sha256"].items():
            self.assertEqual(fit.digest(fit.SURF / name), sha, name)

    def test_curves(self):
        for corner in verify.CORNERS:
            base = json.loads((fit.SURF / f"cells/{corner}.json").read_text())
            table = json.loads((fit.HERE / f"{corner}.json").read_text())
            self.check_sources(table)
            self.assertEqual(table["corner"], corner)
            self.assertEqual(len(table["cells"]), 36)
            for source,row in zip(base["cells"],table["cells"],strict=True):
                self.assertEqual(fit.key(row), fit.key(source))
                for k in ("min_overlap_ps","recovery_ps","width_test_ps","width_pass"):
                    self.assertEqual(source[k], row[k])
                x = row["phase_ps"]
                self.assertEqual(len(x),18)
                self.assertTrue(all(a < b for a,b in zip(x,x[1:])))
                for phase,d,w in zip(x,row["delay_ps"],row["width_ps"],strict=True):
                    self.assertAlmostEqual(fit.predict(row,phase,0,0)[0], d)
                    self.assertAlmostEqual(fit.predict(row,phase,0,0)[1], w)
                    for pin in range(len(row["pattern"])):
                        self.assertGreater(min(fit.predict(row,phase,pin,1000)),0)

    def test_validation(self):
        data = json.loads((fit.HERE / "validation.json").read_text())
        self.check_sources(data)
        self.assertEqual(set(data["corners"]), set(verify.CORNERS))
        for corner, runs in data["corners"].items():
            self.assertEqual(fit.digest(fit.HERE / f"{corner}.json"), runs["table_sha256"])
            self.assertEqual(runs["held_out"]["probes"], 68)
            self.assertEqual(set(runs["circuits"]), set(verify.CASES))
            count = 0
            for name, run in runs["circuits"].items():
                self.assertEqual(run["launches"],16)
                self.assertEqual(run["output_events"],48 if name in ("add2","links") else 64)
                count += run["events"]
                for model in ("isolated","fitted"):
                    for field in ("delay","width","end_rise","end_width"):
                        row = run[model][field]
                        self.assertLessEqual(abs(row["bias_ps"]),row["mae_ps"])
                        self.assertLessEqual(row["mae_ps"],row["max_ps"])
            self.assertEqual(count,1344)
            self.assertEqual(sum(r["events"] for r in runs["fitted_groups"].values()),count)

    def test_overlap_limits(self):
        data = json.loads((fit.HERE / "limits.json").read_text())
        self.check_sources(data)
        self.assertEqual(set(data["corners"]),set(verify.CORNERS))
        for result in data["corners"].values():
            self.assertEqual(result["launches"],len(list(limit.probes())))
            self.assertLessEqual(result["accepted_bad_pulse"],result["launches"]-result["valid"])
            self.assertLessEqual(result["rejected_good_pulse"],result["valid"])
            self.assertEqual(len(result["limits"]),4)
            for case in result["limits"]:
                for name, valid in (("min_valid",True), ("max_invalid",False)):
                    row = case[name]
                    if row is not None:
                        self.assertEqual(row["active"],valid)
                        self.assertEqual(row["screen"],row["overlap_ps"] >= row["guard_ps"])

    def test_extension(self):
        data = json.loads((fit.HERE / "extension.json").read_text())
        frozen = json.loads((fit.HERE / "validation.json").read_text())
        self.check_sources(data)
        for corner, row in data["corners"].items():
            self.assertEqual(row["table_sha256"], frozen["corners"][corner]["table_sha256"])
            for name, trial in row["comparisons"].items():
                if name in verify.CASES:
                    ref = frozen["corners"][corner]["circuits"][name]["fitted"]
                    self.assertEqual(trial["frozen"]["mae_ps"]["end_rise"],ref["end_rise"]["mae_ps"])
                else:
                    raw = json.loads((fit.SURF / f"tile/{name}.json").read_text())
                    self.assertEqual(trial["samples_sha256"],raw["samples_sha256"])
            if corner == "ff":
                result = row["comparisons"]["dot4_ff"]
                for mode in ("frozen","extended"):
                    run = result[mode]
                    self.assertEqual(run["end_events"],36)
                    for launch in (1,3):
                        a,b = [r for r in run["branch_errors"] if r["launch"] == launch and r["node"] in (464,466)]
                        actual, predicted = run["actual_predicted_overlap_ps"][launch]
                        delta = a["rise_error_ps"]+a["width_error_ps"]-b["rise_error_ps"]
                        self.assertAlmostEqual(delta,predicted-actual,delta=.002)


if __name__ == "__main__":
    unittest.main()
