"""Bind each balanced Pareto entry to its archived netlist and routed wiring."""

import json
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest

from surfing.single_rail import evidence
from surfing.single_rail.__main__ import replay_schedule, stimuli


class OptimizedTest(unittest.TestCase):
    def test_rejected_windows_are_replayable(self):
        folder = Path(__file__).with_name("evidence")
        entries = json.loads((folder / "rejected.json").read_text())
        for name, trial in entries.items():
            with self.subTest(name=name), TemporaryDirectory() as tmp:
                variant = Path(tmp)
                with tarfile.open(folder / trial["archive"]) as archive:
                    archive.extractall(variant, filter="data")
                evidence.inventory(variant)
                failed = trial[trial["failed_burst"]]
                self.assertTrue(failed["errors"])
                self.assertEqual(failed["verdict"], "fail")
                self.assertEqual(trial["schedule"], replay_schedule(variant, name, failed["step_ps"]))
                with self.assertRaisesRegex(ValueError, "simulation step"):
                    replay_schedule(variant, name, failed["step_ps"] + 1)

    def test_routes_and_measurements(self):
        folder = Path(__file__).with_name("evidence")
        entries = json.loads((folder / "optimized.json").read_text())
        self.assertTrue(entries)
        for name, trial in entries.items():
            with self.subTest(name=name), TemporaryDirectory() as tmp:
                variant = Path(tmp)
                with tarfile.open(folder / trial["archive"]) as archive:
                    archive.extractall(variant, filter="data")
                route, parts = evidence.inventory(variant)
                self.assertEqual((route, parts), (trial["route"], trial["parts"]))
                self.assertEqual(json.loads((variant / "balance.json").read_text()), trial["balance"])
                timing = trial["schedule"]
                self.assertFalse(trial["balance"]["skip_first"])
                self.assertEqual(len(timing["stages"]), len(trial["banks"]))
                self.assertEqual(sum(b["relays"] for b in trial["banks"]), parts["pulse"]["cells"])
                self.assertAlmostEqual(trial["gdots_s_mm2"],
                                       1e9 / (timing["period_ps"] * route["core_area_um2"]))
                if "route_sha256" in timing["calibration"]:
                    self.assertEqual(timing["calibration"]["route_sha256"], route["sha256"])
                self.assertEqual(timing, replay_schedule(variant, name, trial["training"]["step_ps"]))
                roles = {"training": "carry", "fresh": "fresh", "challenge": "train"}
                if "holdout" in trial:
                    roles["holdout"] = "holdout"
                for role, inputs in roles.items():
                    words = [expected for _, expected in stimuli()[inputs]]
                    r = trial[role]
                    self.assertEqual((r["verdict"], r["errors"], r["launches"]), ("pass", {}, len(words)))
                    self.assertEqual(r["expected_words"], words)
                    self.assertEqual(r["period_ps"], timing["period_ps"])
                    self.assertEqual(r["read_ps"], trial["training"]["read_ps"])
                    self.assertEqual(r["fixed_read"], role != "training")
                    self.assertEqual(r["expected_words"], r["observed_words"])
                    self.assertEqual(len(r["stages"]), len(trial["banks"]))
                    self.assertGreater(r["interconnect"]["coupling_caps"], 0)
                    for bank, stage in zip(trial["banks"], r["stages"], strict=True):
                        self.assertEqual(stage["pulses"], bank["relays"])
                        self.assertGreaterEqual(stage["min_d_margin_ps"], timing["guard_ps"])
