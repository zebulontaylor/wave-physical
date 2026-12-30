"""Check pooled calibration and the independent fixed-read qualification boundary."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.single_rail import generic_probe, generic_probe_tune as probe, generic_vectors
from surfing.single_rail import generic_tune as tune
from surfing.single_rail.test_generic_probe import example
from surfing.single_rail.test_generic_transient import fixture


HASHES = {"design.spef": "extracted"}


class SelectionTest(unittest.TestCase):
    def test_fixed_seed_excludes_the_complete_model_pool(self):
        design, timing = example()
        with patch.object(generic_probe.generic_cost, "_Timing", return_value=timing):
            selected = probe._selection(design, HASHES, None, None)
            self.assertEqual(selected, probe._selection(design, HASHES, None, None))
        words = selected["words"]
        pool = set(selected["pool"])
        self.assertEqual(len(set().union(*words.values())), 32)
        self.assertTrue(pool.issuperset(words["probe"]))
        self.assertTrue(pool.isdisjoint(words["independent"]))
        self.assertTrue(set(generic_vectors.word_bursts(len(design["inputs"]))["holdout"])
                        .isdisjoint(set().union(*words.values())))

    def test_no_independent_words_remaining(self):
        design, _ = example()
        design["inputs"] = design["inputs"][:5]
        sample = sorted(set(generic_probe.pool(5)))
        with patch.object(generic_probe, "challenge", return_value=sample):
            with self.assertRaisesRegex(ValueError, "independent inputs"):
                probe._selection(design, HASHES, None, None)


class ProbeFitTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "test"
        self.candidate = self.root / "candidate"
        (self.candidate / "route").mkdir(parents=True)
        self.design, timing = example()
        self.interface = {k: self.design[k] for k in ("inputs", "outputs")}
        tune.write_json(self.candidate / "route/summary.json", dict(sha256=HASHES))
        tune.write_json(self.candidate / "design.json", self.design)
        (self.candidate / "proof.json").write_text("proof")
        self.calls = []
        self.errors = {}
        meta, time, volts = fixture()
        self.seed = meta["schedule"]
        self.measured = tune.window_fit._measure(meta, time, volts, None,
                            audit=tune.generic_transient.audit(meta, time, volts))[0]
        self.fits = []
        for obj, name, options in (
                (generic_probe.generic_cost, "_Timing", dict(return_value=timing)),
                (probe, "_candidate", dict(return_value=(self.design, HASHES, self.seed, {}))),
                (probe, "_measure", dict(side_effect=self.measure)),
                (tune.generic_transient, "run", dict(side_effect=self.transient))):
            mock = patch.object(obj, name, **options)
            mock.start()
            self.addCleanup(mock.stop)

    def measure(self, path, schedule, result):
        from copy import deepcopy
        self.fits.append(path.name)
        self.assertEqual(schedule, self.seed)
        self.assertEqual(path.parent.name, "seed")
        measured = deepcopy(self.measured)
        if path.name == "probe":
            measured[0]["relays"]["l0_10"] = (410, -40)
        return measured

    def transient(self, path, candidate, schedule, words, *, interface, corner, step_ps, read_ps):
        self.assertEqual(candidate, self.candidate)
        folder, role = path.parent.name, path.name
        self.calls.append((folder, role, read_ps))
        if folder == "verified" and role != "training":
            frozen = tune._read(self.out / "frozen.json")
            self.assertEqual(frozen["read_ps"], read_ps)
            self.assertEqual(frozen["selection_sha256"], tune.digest(self.out / "selection.json"))
            self.assertEqual(frozen["schedule_sha256"], tune.digest(self.out / "schedule.json"))
        errors = self.errors.get((folder, role), {})
        expected = generic_vectors.results(self.design, words)
        return dict(route_sha256=HASHES, input_words=words, launches=len(words), errors=errors,
                    expected_words=expected, observed_words=expected, step_ps=step_ps,
                    period_ps=schedule["period_ps"], guard_ps=schedule["guard_ps"], read_guard_ps=20,
                    corner=corner, supply_v=1.8, passed=not errors, verdict="fail" if errors else "pass",
                    fixed_read=read_ps is not None, read_ps=read_ps or 300 + len(self.calls),
                    margin_ps=[40, 40], samples_sha256=folder + role, meta_sha256=role,
                    occupied_pj=.2, intervals_pj=[.2] * len(words))

    def run_probe(self, target=200):
        report = probe.run(self.out, self.candidate, interface=self.interface, target_ps=target)
        self.assertEqual(report, tune._read(self.out / "summary.json"))
        return report

    def test_three_way_measurement_and_frozen_read(self):
        self.errors["seed", "probe"] = {"d": 1}
        result = self.run_probe()
        self.assertTrue(result["passed"], result.get("error"))
        self.assertFalse(result["meets_target"])
        self.assertEqual(result["launches"], 32)
        self.assertEqual(self.fits, ["training", "fresh", "probe"])
        self.assertEqual(self.calls, [("seed", "training", None), ("seed", "fresh", 301),
                                     ("seed", "probe", 301), ("verified", "training", None),
                                     ("verified", "fresh", 304), ("verified", "probe", 304),
                                     ("verified", "independent", 304)])
        plan = result["schedule"]
        self.assertEqual(plan["stages"][0]["relays"]["l0_10"][0], 410)
        self.assertEqual(plan["guard_ps"], 30)
        self.assertGreater(plan["period_ps"], plan["min_period_ps"])
        for key, margin in plan["calibration"]["projected_safety_ps"].items():
            if not key.endswith("_lead"):
                self.assertGreaterEqual(margin, 30)

    def test_early_rejection_and_no_retune(self):
        self.errors["verified", "independent"] = {"d": 2}
        result = self.run_probe(target=900)
        self.assertFalse(result["passed"])
        self.assertIn("independent", result["error"])
        self.assertEqual(result["period_ps"], 900)
        self.assertEqual(self.calls[-1], ("verified", "independent", 304))
        self.assertEqual(len(self.fits), 3)

    def test_missing_pulse_stops_before_fitting(self):
        self.errors["seed", "fresh"] = {"e": 1}
        result = self.run_probe()
        self.assertFalse(result["passed"])
        self.assertFalse(self.fits)
        self.assertEqual(len(self.calls), 2)
        self.assertFalse((self.out / "frozen.json").exists())

    def test_postcheck_uses_frozen_read_for_every_burst(self):
        result = self.run_probe()
        self.assertTrue(result["passed"])
        self.calls.clear()
        self.errors["replay", "another"] = {"d": 3}
        vectors = {"another": [(0, 0)], "last": [(0, 0)]}
        options = dict(interface=self.interface, frozen=self.out, bursts=vectors)
        external = probe.verify(self.root / "replay", self.candidate, **options)
        self.assertFalse(external["passed"])
        self.assertEqual(self.calls, [("replay", "another", 304), ("replay", "last", 304)])
        (self.out / "selection.json").write_text("changed")
        self.calls.clear()
        external = probe.verify(self.root / "stale", self.candidate, **options)
        self.assertFalse(external["passed"])
        self.assertFalse(self.calls)
