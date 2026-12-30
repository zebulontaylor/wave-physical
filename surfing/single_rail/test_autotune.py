"""Exercise the fit and freeze boundary without running a physical job."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.single_rail import autotune, qualification, stress, window_fit
from surfing.single_rail.route import digest, write_json


class AutotuneTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / "run"
        self.variant = self.root / "dot"
        self.variant.mkdir()
        self.saved = qualification._json(qualification.FOLDER / "p1230e138.json")
        self.route = {key: self.saved[key] for key in ("route", "banks", "parts")}
        self.schedule = self.saved["schedule"]
        write_json(self.variant / "schedule.json", self.schedule)
        self.calls = []
        for name, replacement in (("_route", lambda _: deepcopy(self.route)),
                                  ("_measure", self.measure)):
            mock = patch.object(qualification, name, replacement)
            mock.start()
            self.addCleanup(mock.stop)

    def measure(self, variant, schedule, folder, words, read_ps, **kwargs):
        self.calls.append((folder.name, read_ps))
        self.assertEqual(variant, self.variant)
        self.assertEqual(schedule, self.saved["schedule"])
        self.assertFalse(kwargs["measure_only"])
        if folder.name == "directed":
            self.assertIsNone(kwargs["seed"])
            self.assertEqual(tuple(words), stress.DIRECTED)
            burst = self.saved["stress"]["directed"]
            return burst, burst["leaf_measurements"]
        return self.saved[folder.name], self.saved["leaf_measurements"][folder.name]

    def test_closure_winner_and_directed_failure(self):
        source = self.root / "closure.json"
        row = dict(variant="dot", proved=True, wiring="extracted",
                   area_um2=self.route["route"]["cell_area_um2"],
                   route_sha256=self.route["route"]["sha256"],
                   schedule_sha256=digest(self.variant / "schedule.json"))
        write_json(source, dict(best="dot", variants=[row]))
        report = autotune.run(source, self.out, verify_only=True)
        self.assertEqual(report["qualification"]["verdict"], "pass")
        self.assertEqual(report["stress"]["directed"]["errors"], {"d": 1})
        self.assertEqual(report["verdict"], "fail")
        self.assertTrue(report["energy_pass"])
        self.assertEqual(report["fresh_occupied_pj"], self.saved["fresh"]["occupied_pj"])
        self.assertEqual(self.calls, [("training", None)] + [
            (role, self.saved["read_ps"]) for role in ("fresh", "challenge", "holdout", "directed")])
        self.assertEqual(qualification._json(self.out / "verified/schedule.json"), self.schedule)
        self.assertEqual(qualification._json(self.out / "autotune.json"), report)
        write_json(self.variant / "schedule.json", {})
        stale = autotune.run(source, self.root / "stale", verify_only=True)
        self.assertIn("disagrees", stale["error"])

    def test_budget_and_input_rejections(self):
        report = autotune.run(self.variant, self.out, area_limit=2000)
        self.assertFalse(report["area_pass"])
        self.assertFalse(self.calls)
        for key, value in (("step_ps", 2), ("corner", "ff"), ("guard_ps", 29)):
            with self.subTest(key=key), patch.dict(self.saved["fresh"], {key: value}):
                result = autotune.run(self.variant, self.root / key, verify_only=True)
                self.assertEqual(result["verdict"], "fail")
                self.assertIn("conditions", result["error"])
                self.assertEqual(self.calls[-1][0], "fresh")
        with self.assertRaises(ValueError):
            autotune.run(self.variant, self.out, verify_only=True, period=1230)
        with self.assertRaises(FileExistsError):
            autotune.run(self.variant, self.out)

    def test_random_stress_keeps_seed_and_read_after_directed_failure(self):
        def measure(variant, schedule, folder, words, read_ps, **kwargs):
            if folder.name == "random":
                self.assertEqual(kwargs["seed"], 46293)
                self.assertEqual(words, stress.random_words(12, 46293))
                self.assertEqual(read_ps, self.saved["read_ps"])
                self.assertTrue(kwargs["directed"])
                raise ValueError("stop at random replay")
            return self.measure(variant, schedule, folder, words, read_ps, **kwargs)

        with patch.object(qualification, "_measure", measure):
            report = autotune.run(self.variant, self.out, verify_only=True, random_count=12, seed=46293)
        self.assertEqual(report["error"], "stop at random replay")
        self.assertEqual(report["stress"]["directed"]["verdict"], "fail")

    def test_fit_all_reserves_holdout_and_freezes_read(self):
        fit = deepcopy(self.schedule)
        fit["calibration"].update(corner="tt", step_ps=5, supply_v=1.8,
                                  traces=dict(training={}, fresh={}, challenge={}))
        self.saved["schedule"] = fit
        with (patch.object(window_fit, "fit", return_value=fit) as project,
              patch.object(autotune.trial, "burst", side_effect=[
                  self.saved[role] for role in ("training", "fresh", "challenge")]) as screen):
            report = autotune.run(self.variant, self.out, trace=self.root / "previous",
                                  period=1230, eval_width=138, lead="auto", fit_all=True,
                                  energy_limit_pj=6)
        project.assert_called_once_with(self.root / "previous", 1230, eval_width_ps=138,
                                        lead_ps="auto", training_only=False, reserve_ps=0)
        self.assertEqual([c.args[2].name for c in screen.call_args_list],
                         ["training", "fresh", "challenge"])
        self.assertEqual(report["qualification"]["verdict"], "pass")
        self.assertEqual(report["reused_roles"], ["challenge", "fresh", "training"])
        self.assertFalse(report["energy_pass"])
        self.assertEqual(self.calls[0], ("training", None))
        self.assertEqual(self.calls[-2], ("holdout", self.saved["read_ps"]))

    def test_repairable_guard_misses_exhaust_the_fit_budget(self):
        first = deepcopy(self.schedule)
        first["calibration"].update(corner="tt", step_ps=5, supply_v=1.8, traces=dict(training={}))
        second = dict(first, period_ps=1250)
        failed = dict(self.saved["training"], verdict="fail", errors={"d": 1})
        with (patch.object(window_fit, "fit", side_effect=[first, second]) as project,
              patch.object(autotune.trial, "stimuli") as verification,
              patch.object(autotune.trial, "burst", return_value=failed)):
            report = autotune.run(self.variant, self.out, attempts=2)
        verification.assert_not_called()
        self.assertEqual([row["folder"] for row in report["attempts"]], ["seed", "fit01", "fit02"])
        self.assertEqual([c.kwargs["reserve_ps"] for c in project.call_args_list], [20, 40])
        self.assertTrue(all(c.kwargs["training_only"] for c in project.call_args_list))
        self.assertTrue(all(row["training"]["errors"] == {"d": 1} for row in report["attempts"]))
        self.assertIn("exhausted", report["error"])
        self.assertFalse(self.calls)

    def test_reject_foreign_calibration(self):
        first = deepcopy(self.schedule)
        first["calibration"].update(corner="tt", step_ps=5, supply_v=1.8, traces=dict(training={}))
        for key, value in (("step_ps", 10), ("corner", "ff"), ("route_sha256", {}),
                           ("traces", dict(training={}, holdout={}))):
            with self.subTest(key=key), patch.dict(first["calibration"], {key: value}):
                with patch.object(window_fit, "fit", return_value=first):
                    report = autotune.run(self.variant, self.root / key, trace=self.root / "prior")
                self.assertIn("expected the requested TT", report["error"])
                self.assertFalse(self.calls)
