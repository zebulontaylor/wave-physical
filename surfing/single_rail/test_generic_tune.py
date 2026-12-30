"""Fit synthetic relay traces and check which bursts can affect the schedule."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.single_rail import generic_tune as tune
from surfing.single_rail.test_generic_transient import SCHEDULE, fixture


ROUTE = {"design.spef": "extracted"}


class TimingFitTest(unittest.TestCase):
    def setUp(self):
        self.meta, self.time, self.volts = fixture()
        self.trial = tune._Trial(Path("seed"), SCHEDULE, {}, {})
        self.rows = list(zip(self.meta["words"], self.meta["expected_words"], strict=True))

    def fit(self):
        result = tune.generic_transient.audit(self.meta, self.time, self.volts)
        self.trial.bursts["training"] = dict(result, route_sha256=ROUTE, samples_sha256="raw")
        with patch.object(tune, "_samples", return_value=(self.meta, self.time, self.volts)):
            return tune._fit(self.trial, dict(training=self.rows), None, 60)

    def test_measured_bounds_and_all_low_burst(self):
        fit = self.fit()
        self.assertEqual(fit["period_ps"], fit["min_period_ps"] + 60)
        self.assertEqual([len(stage["relays"]) for stage in fit["stages"]], [1, 12])
        self.assertEqual(fit["calibration"]["route_sha256"], ROUTE)
        self.assertLess(fit["eval_width_ps"], SCHEDULE["eval_width_ps"])
        self.assertGreaterEqual(fit["stages"][0]["reset_late_ps"],
                                fit["stages"][0]["measured_max_reset_ps"] + 2 * tune.STEP_PS)
        bank = self.meta["stages"][0]
        pulse, = bank["pulses"]
        for key in ("x", "d"):
            self.volts[pulse[key]] = [0] * len(self.time)
        pulse["values"] = [0] * len(self.rows)
        stage = self.fit()["stages"][0]
        self.assertGreaterEqual(stage["x_late_ps"], bank["x_late_ps"])
        self.assertGreaterEqual(stage["reset_late_ps"], bank["reset_late_ps"])

    def test_guard_miss_requires_valid_midpoint(self):
        self.volts["pin_l0_10_d"][1320 // 5] = 0
        fit = self.fit()
        self.assertEqual(fit["calibration"]["traces"]["training"]["errors"], {"d": 1})
        self.volts["pin_l0_10_d"][1390 // 5] = 0
        with self.assertRaisesRegex(ValueError, "reliable D"):
            self.fit()

    def test_short_leaf_increases_root_width(self):
        self.trial.bursts["training"] = {}
        self.volts["pin_l0_10_e"][800 // 5:840 // 5] = [0] * 8
        with patch.object(tune, "_samples", return_value=(self.meta, self.time, self.volts)):
            width = tune._widen(self.trial, "training", self.rows)
        self.assertEqual(self.trial.attempt["shortest_e_leaf_ps"], 60)
        self.assertEqual(width, 125)

    def test_reject_changed_or_reserved_samples(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp) / "training"
            folder.mkdir()
            tune.write_json(folder / "meta.json", self.meta)
            result = dict(meta_sha256="other")
            with self.assertRaisesRegex(RuntimeError, "changed"):
                tune._samples(folder, SCHEDULE, self.rows, result)
        self.trial.bursts["holdout"] = {}
        with self.assertRaisesRegex(ValueError, "holdout"):
            tune._fit(self.trial, {}, None, 60)


class SearchTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.candidate = Path(tmp.name)
        self.out = self.candidate / "run"
        (self.candidate / "route").mkdir()
        tune.write_json(self.candidate / "route/summary.json", dict(sha256=ROUTE))
        tune.write_json(self.candidate / "schedule.json", SCHEDULE)
        self.interface = dict(inputs=[f"i{i}" for i in range(6)], outputs=["o0"])
        relay = dict(name="q", type="pulse_relay", stage=0,
                     pins=dict(D="i0", X="o0", E="eval0", FAST="phase0"))
        design = dict(self.interface, cells=[relay], phases=["phase0"], evaluates=["eval0"])
        tune.write_json(self.candidate / "design.json", design)
        self.calls = []
        self.faults = {}
        self.changes = {}
        self.projections = []
        for module, name, callback in ((tune.generic_transient, "run", self.transient),
                                       (tune, "_fit", self.project)):
            mock = patch.object(module, name, side_effect=callback)
            mock.start()
            self.addCleanup(mock.stop)

    def transient(self, out, candidate, schedule, words, *, interface, corner, step_ps, read_ps):
        self.assertEqual(candidate, self.candidate)
        self.assertEqual(interface, self.interface)
        trial = out.parent.name
        role = out.name
        self.calls.append((trial, role, read_ps))
        errors = self.faults.get((trial, role), {})
        expected = [word & 1 for word in words]
        result = dict(passed=not errors, errors=errors, verdict="fail" if errors else "pass",
                      period_ps=schedule["period_ps"], fixed_read=read_ps is not None,
                      route_sha256=ROUTE, step_ps=step_ps, corner=corner, supply_v=1.8,
                      read_guard_ps=20, guard_ps=30, margin_ps=[40, 40],
                      read_ps=read_ps or 500 + len(self.calls), occupied_pj=0.25,
                      input_words=words, expected_words=expected, observed_words=expected,
                      launches=len(words),
                      samples_sha256=trial + "_" + role)
        return dict(result, **self.changes.get(role, {}))

    def project(self, trial, vectors, target, reserve, *, width=None, extra_recovery=0):
        self.assertNotIn("holdout", vectors)
        self.projections.append((trial.folder.name, list(trial.bursts), width, extra_recovery))
        return dict(SCHEDULE, period_ps=target or 400 + reserve, eval_width_ps=width or 80,
                    min_period_ps=400)

    def tune(self, period_ps=None):
        result = tune.run(self.out, self.candidate, interface=self.interface, period_ps=period_ps)
        self.assertEqual(tune._read(self.out / "summary.json"), result)
        return result

    def test_repair_then_train_once_and_freeze(self):
        self.faults["fit1", "fresh"] = {"d": 1}
        result = self.tune()
        self.assertTrue(result["passed"], result.get("error"))
        self.assertEqual(result["launches"], 24)
        self.assertEqual(result["fresh_occupied_pj"], .25)
        self.assertEqual(result["holdout_overlap_words"], [])
        self.assertEqual(self.projections, [("seed", ["training"], None, 0),
                                           ("fit1", ["training", "fresh"], None, 0)])
        self.assertEqual(self.calls, [("seed", "training", None), ("fit1", "training", None),
                                     ("fit1", "fresh", 502), ("fit2", "training", None),
                                     ("fit2", "fresh", 504), ("fit2", "holdout", 504)])
        self.assertEqual(result["schedule_sha256"], tune.digest(self.out / "schedule.json"))

    def test_no_retry_after_holdout(self):
        self.faults["fit1", "holdout"] = {"reset": 1}
        result = self.tune(500)
        self.assertFalse(result["passed"])
        self.assertEqual(result["period_ps"], 500)
        self.assertIn("holdout", result["error"])
        self.assertEqual(len(self.projections), 1)
        self.assertEqual(self.calls[-1], ("fit1", "holdout", 502))
        self.assertIn("schedule_sha256", result)

    def test_reject_stale_seed_before_training(self):
        tune.write_json(self.candidate / "physical.json",
                        dict(schedule=SCHEDULE, route_sha256=ROUTE, schedule_sha256="other"))
        result = self.tune()
        self.assertFalse(result["passed"])
        self.assertIn("physical ranking", result["error"])
        self.assertFalse(self.calls)

    def test_reject_holdout_derived_schedule(self):
        calibration = dict(route_sha256=ROUTE, step_ps=5, corner="tt", supply_v=1.8,
                           traces=dict(training={}, holdout={}))
        with self.assertRaisesRegex(ValueError, "reserved"):
            tune._validate(dict(SCHEDULE, calibration=calibration), ROUTE)

    def test_weak_leaf_and_reset_retry_use_last_usable_source(self):
        self.faults["fit1", "training"] = {"e": 2}
        self.faults["fit2", "training"] = {"reset": 1}
        with patch.object(tune, "_widen", return_value=100):
            result = self.tune()
        self.assertTrue(result["passed"])
        self.assertEqual(self.projections[-2:], [("seed", ["training"], 100, 0),
                                                 ("seed", ["training"], 100, tune.GUARD_PS)])
        self.assertEqual(result["folder"], "fit3")
        self.assertEqual([role for _, role, _ in self.calls].count("fresh"), 1)

    def test_target_below_projection_stops_after_seed(self):
        with patch.object(tune, "_fit", side_effect=RuntimeError("below projected minimum")):
            result = self.tune(100)
        self.assertFalse(result["passed"])
        self.assertNotIn("schedule_sha256", result)
        self.assertEqual(self.calls, [("seed", "training", None)])

    def test_fixed_external_replay_checks_every_reference_before_simulation(self):
        bursts = dict(training=[(2, 0)], independent=[(5, 0)])
        verify = dict(interface=self.interface, schedule=SCHEDULE, read_ps=801, bursts=bursts)
        result = tune.verify(self.out, self.candidate, **verify)
        self.assertFalse(result["passed"])
        self.assertIn("reference", result["error"])
        self.assertFalse(self.calls)
        bursts["independent"] = [(5, 1)]
        replay = tune.verify(self.out.parent / "replay", self.candidate, **verify)
        self.assertTrue(replay["passed"], replay.get("error"))
        self.assertEqual(self.calls, [("replay", "training", 801), ("replay", "independent", 801)])
        self.assertFalse(self.projections)

    def test_reject_changed_read_and_route(self):
        for index, field in enumerate((dict(read_ps=1), dict(route_sha256={}), dict(step_ps=10),
                                       dict(input_words=[]))):
            self.out = self.candidate / f"case{index}"
            self.changes["fresh"] = field
            result = self.tune()
            self.assertFalse(result["passed"])
            self.assertIn("changed", result["error"])
            self.assertEqual(self.calls[-1][1], "fresh")
