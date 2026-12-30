import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.single_rail.fit_banks import Bank, fit, fit_repair, measure, solve
from surfing.single_rail.test_pulse_check import fixture


class FitBanksTest(unittest.TestCase):
    def test_repair_traces(self):
        with TemporaryDirectory() as tmp:
            trial = Path(tmp)
            samples = {}
            for role in ("training", "fresh", "challenge"):
                folder = trial / role
                folder.mkdir()
                meta, time, volts = fixture()
                schedule = dict(period_ps=600, guard_ps=20, eval_width_ps=100,
                                phases_ps=[0], widths_ps=[300], eval_ps=[100],
                                stages=meta["stages"])
                meta.update(schedule=schedule, corner="tt", route_sha256={"design": "a"})
                (folder / "meta.json").write_text(json.dumps(meta))
                samples[folder] = time, volts
            (trial / "schedule.json").write_text(json.dumps(schedule))
            (trial / "holdout").mkdir()
            with (patch("surfing.single_rail.fit_banks.vectors",
                        return_value=[(word, int(bool(word))) for word in meta["words"]]),
                  patch("surfing.single_rail.fit_banks.read_raw",
                        side_effect=lambda raw, stop: samples[raw.parent]),
                  patch("surfing.single_rail.fit_banks.payload_sha256", return_value="hash")):
                volts["d0"][1920 // 5] = 0
                plan = fit_repair(trial, 600)
                traces = plan["calibration"]["traces"]
                self.assertEqual(set(traces), {"training", "fresh", "challenge"})
                self.assertEqual(traces["challenge"]["errors"], {"d": 1})
                self.assertLess(plan["stages"][0]["measured_d_margin_ps"], 20)
                self.assertGreater(plan["eval_ps"][0], 100)
                with self.assertRaisesRegex(ValueError, "holdout"):
                    fit_repair(trial / "holdout")
                volts["d0"][1990 // 5] = 0
                with self.assertRaisesRegex(ValueError, "no reliable D band"):
                    fit_repair(trial)
                volts["sum0"][2010 // 5] = 0
                with self.assertRaisesRegex(ValueError, "training burst has errors"):
                    fit_repair(trial)
                for key, value in (("step_ps", 6), ("route_sha256", {}), ("words", [])):
                    (folder / "meta.json").write_text(json.dumps(dict(meta, **{key: value})))
                    with self.assertRaises(ValueError):
                        fit_repair(trial)

    def test_one_bank_and_data_fault(self):
        meta, time, volts = fixture()
        banks, errors = measure(meta, time, volts)
        self.assertEqual(errors, {})
        plan, margins = solve(banks, 100, 600)
        self.assertEqual(len(plan["widths_ps"]), 1)
        self.assertGreater(min(margins.values()), 0)
        volts["d0"][2000 // 5] = 0
        with self.assertRaisesRegex(ValueError, "training burst has errors"):
            measure(meta, time, volts)

    def test_three_banks_with_independent_resets(self):
        banks = [Bank(125.5, 136, 130, 160, 80, {}),
                 Bank(200.1, 110.1, 148, 175, 95, {}),
                 Bank(180, 70, 192, 210, 100, {})]
        plan, margins = solve(banks, 100)
        # The first reset must wait for the second bank's setup and hold.
        self.assertEqual(plan["min_period_ps"], 201 + 111 + 161)
        self.assertGreater(min(margins.values()), 0)
        with self.assertRaisesRegex(ValueError, "below minimum"):
            solve(banks, 100, plan["min_period_ps"] - 1)

        plan, margins = solve(banks, 100, 600)
        self.assertEqual(len(set(plan["widths_ps"])), 3)
        self.assertEqual([e - f for e, f in zip(plan["eval_ps"], plan["phases_ps"])],
                         [80, 95, 100])
        self.assertLessEqual(abs(margins["bank1_setup"] - margins["bank1_hold"]), 1)
        self.assertLessEqual(abs(margins["bank1_hold"] - margins["bank0_reset"]), 2)
        self.assertLessEqual(abs(margins["bank2_tail"] - margins["bank2_reset"]), 1)

    def test_only_carry_training(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "training"
            folder.mkdir()
            (folder / "meta.json").write_text(json.dumps({"words": [0] * 8}))
            with self.assertRaisesRegex(ValueError, "carry training words"):
                fit(folder)
            with self.assertRaisesRegex(ValueError, "training directory"):
                fit(Path(tmp) / "fresh")


if __name__ == "__main__":
    unittest.main()
