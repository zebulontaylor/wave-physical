"""Check registered holdout continuations without running ngspice or OpenROAD."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from surfing.compile import emit
from surfing.compile_io import bench, check, replay, schedule
from surfing.compile_io.test_interface import wires


class RegisteredReplay(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "training"
        self.g = wires(3)
        self.train = [(x, emit.evaluate(self.g, x)[1]) for x in (0, 1, 2)]
        self.test = [(x, emit.evaluate(self.g, x)[1]) for x in (4, 5)]
        self.runs = []
        self.accept = True

        def stage(d, dest):
            dest.mkdir()
            (dest / "run.sp").write_text(d["deck"])
            (dest / "cells.spice").write_text(d["profile"])

        def simulate(dest):
            self.runs.append(dest)
            (dest / "run.log").write_text("completed")
            (dest / "trace.raw").write_bytes(b"pass" if self.accept and dest.name != "trial-0" else b"fail")

        def measure(d, dest):
            passed = (dest / "trace.raw").read_bytes() == b"pass"
            report = emit.metadata(d)
            report.update(
                passed=passed,
                errors={} if passed else {"capture": "wrong capture"},
                samples_sha256=replay.digest(dest / "trace.raw"),
                events_sha256=schedule.save(dest / "pins.json", {"passed": passed}),
                read_ps=d["cycles"] * d["source"]["period_ps"] + d["read_delay_ps"],
                launch={"slack_ps": {"ext_pre": 45, "ext_post": 50, "tx_pre": 30, "tx_post": 70}},
            )
            return report

        bounds = {
            "start": [1098.194, 1, 2],
            "end": [1288.226, 7, 3],
            "data_slew": [33.405, 33.883],
            "clock_slew": [19.585, 29.781],
        }
        for mock in (
            patch.object(bench, "stage", stage),
            patch.object(bench.run, "simulate", simulate),
            patch.object(check, "measure", measure),
            patch.object(schedule.trace, "read_raw", return_value=([], {})),
            patch.object(schedule, "samples", return_value=bounds),
        ):
            mock.start()
            self.addCleanup(mock.stop)
        self.plan = schedule.select(self.g, self.train, self.source, balance=True)
        self.assertTrue(self.plan["passed"])
        self.assertEqual(len(self.plan["trials"]), 2)
        self.runs.clear()

    def resume(self, name, holdout, **options):
        options.setdefault("balance", True)
        return replay.resume(self.g, self.train, self.root / name, self.source, holdout=holdout, **options)

    def no_peek(self):
        self.fail("read holdout before successful verification")

    def test_remeasure_then_holdout_only(self):
        work = self.root / "continued"

        def snapshot():
            return {p: replay.digest(p) for p in self.source.rglob("*") if p.is_file()}

        before = snapshot()
        called = []

        def load():
            called.append(True)
            self.assertEqual(replay.digest(work / "frozen.json"), self.plan["frozen_sha256"])
            self.assertTrue((work / "trial-0/trace.raw").samefile(self.source / "trial-0/trace.raw"))
            self.assertFalse(self.runs)
            return self.test

        plan = self.resume("continued", load)
        self.assertTrue(plan["passed"])
        self.assertEqual(called, [True])
        self.assertEqual(self.runs, [work / "holdout"])
        self.assertEqual(plan["trials"], self.plan["trials"])
        for key, value in self.plan["selected"].items():
            self.assertEqual(plan["holdout"][key], value)
        self.assertEqual(snapshot(), before)

    def test_tampered_files_and_decisions(self):
        for i, file in enumerate(
            (
                "trial-0/results.json",
                "trial-1/run.sp",
                "trial-0/cells.spice",
                "trial-1/trace.raw",
                "trial-0/pins.json",
                "frozen.json",
            )
        ):
            path = self.source / file
            old = path.read_bytes()
            path.write_bytes(old + b"changed")
            with self.subTest(file=file), self.assertRaises(ValueError):
                self.resume(f"changed-{i}", self.no_peek)
            path.write_bytes(old)
        # The winner and its digest still match. The rejected trial's timing
        # interval was altered, so a replay must independently recompute it.
        self.plan["trials"][0]["period_ranges"][0]["min_ps"] += 1
        schedule.save(self.source / "schedule.json", self.plan)
        with self.assertRaisesRegex(ValueError, "search differs"):
            self.resume("bad-range", self.no_peek)
        self.assertFalse(self.runs)

    def test_wrong_policy_or_prior_holdout(self):
        for i, options in enumerate(
            ({"max_trials": 1}, {"balance": False}, {"period": 800}, {"folded": False}, {"corner": "ff"})
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.resume(f"option-{i}", self.no_peek, **options)
        with self.assertRaisesRegex(ValueError, "outside"):
            self.resume("training/subdir", self.no_peek)
        with self.assertRaisesRegex(TypeError, "deferred"):
            self.resume("eager", self.test)
        (self.source / "holdout").mkdir()
        with self.assertRaisesRegex(ValueError, "without a holdout"):
            self.resume("again", self.no_peek)
        self.assertFalse(self.runs)

    def test_disjoint_inputs_and_immutable_freeze(self):
        with self.assertRaisesRegex(ValueError, "repeats an input"):
            self.resume("repeats", lambda: self.test + self.train[:1])

        def changed():
            (self.root / "swap/frozen.json").write_text("{}")
            return self.test

        with self.assertRaisesRegex(ValueError, "frozen setting"):
            self.resume("swap", changed)
        self.assertFalse(self.runs)

    def test_failed_holdout_cannot_retune(self):
        self.accept = False
        plan = self.resume("reject", lambda: self.test)
        self.assertFalse(plan["passed"])
        self.assertIn("holdout", plan["errors"])
        self.assertEqual(self.runs, [self.root / "reject/holdout"])
        self.assertEqual(plan["selected"], self.plan["selected"])
        saved = json.loads((self.root / "reject/schedule.json").read_text())
        self.assertEqual(saved["verdict"], "fail")
