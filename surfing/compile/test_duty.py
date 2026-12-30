"""Verify the advisory screen with frozen measurements and shifted edges."""

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compile.duty import EVIDENCE, defaults, screen


class DutyTest(unittest.TestCase):
    def test_project(self):
        ref = json.loads((EVIDENCE/"add8_wave_tt.json").read_bytes())
        before = screen("tt", 720, None, 70, references=[ref])
        self.assertEqual(before["prediction"], "pass")
        m = before["margins_ps"]
        self.assertEqual(m["setup"], ref["launch"]["min_setup_ps"])
        self.assertEqual(m["gap"], ref["inputs_at_half_supply"]["gap"]["ps"])
        # 30 ps longer period, 10 ps longer high, 15 ps earlier input.
        after = screen("tt", 750, 370, 55, references=[ref])["margins_ps"]
        for key, delta in dict(setup=15, hold=5, overlap=0, gap=20,
                               timing_high=0, gates_low=20).items():
            self.assertAlmostEqual(after[key]-m[key], delta)
        ref["source"]["high_ps"] = 370
        same = screen("tt", 720, 370, 70, references=[ref])
        self.assertEqual(same["margins_ps"], m)

    def test_search_axes(self):
        for corner, period in (("tt",720), ("ff",500), ("ss",2400)):
            axes = defaults(corner)
            self.assertEqual(axes["duty_permille"], [500,375,625])
            self.assertEqual(axes["offset_ps"][0], 70)
            worst = []
            for phase in axes["offset_ps"]:
                trials = [screen(corner, period, round(d*period/1000), phase)
                          for d in axes["duty_permille"]]
                self.assertEqual([r["prediction"] for r in trials], ["pass","unknown","unknown"])
                for row in trials:
                    self.assertGreater(row["min_margin_ps"], 0)
                    self.assertFalse(row["impossible"])
                    self.assertEqual(row["references"], ["add8_wave", "small_hd_wave"])
                    json.dumps(row, allow_nan=False)
                worst.append(min(r["margins_ps"][k] for r in trials for k in ("setup","hold")))
            self.assertGreater(worst[1], worst[0])

    def test_short_low_can_clip_pulse(self):
        default = screen("ss", 2400, 1200, 70)
        longer = screen("ss", 2400, 1470, 70)
        self.assertEqual(longer["prediction"], "unknown")
        self.assertLess(longer["tap_headroom_ps"], 0)
        for margin in ("hold", "timing_high", "gap"):
            self.assertAlmostEqual(default["margins_ps"][margin]-longer["margins_ps"][margin], 270)

    def test_soft_prediction(self):
        for high, phase, limit in ((360,200,"setup"), (665,70,"gap"), (50,70,"pulse")):
            row = screen("tt", 720, high, phase)
            self.assertEqual(row["prediction"], "fail")
            self.assertFalse(row["impossible"])
            self.assertLess(row["min_margin_ps"], 0)
            if limit == "pulse":
                self.assertLess(row["margins_ps"]["timing_high"], 0)
            else:
                self.assertLess(row["margins_ps"][limit], 0)
        missing = screen("ss", 2400, 1200, 70, references=[])
        self.assertEqual(missing["prediction"], "unknown")
        self.assertFalse(missing["impossible"])

    def test_source_limits(self):
        for args in ((720,30,70), (720,690,70), (720,360,360), (720,360,-360),
                     (239,120,70), (720,360.5,70)):
            row = screen("tt", *args)
            self.assertTrue(row["impossible"])
            self.assertEqual(row["prediction"], "fail")

    def test_unseen_graph(self):
        projected = screen("tt", 720, None, 70)
        self.assertNotIn("parity_wave", projected["references"])
        for suffix in ("", "_holdout"):
            evidence = EVIDENCE/f"parity_wave_tt{suffix}.json"
            row = json.loads(evidence.read_bytes())
            src = row["source"]
            self.assertEqual((src["period_ps"], row["data_offset_ps"]), (720, 70))
            self.assertEqual(projected["prediction"], row["verdict"])
            # The launch prediction transfers here, but it is not a bound
            # on the shortest pulse in a different logic network.
            self.assertGreater(row["launch"]["min_setup_ps"], projected["margins_ps"]["setup"])
            self.assertLess(row["quality"]["gates"]["width_ps"][0],
                            projected["margins_ps"]["gates_high"])


if __name__ == "__main__":
    unittest.main()
