"""Exercise common phase fitting with sampled pulses at all 104 relays."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.single_rail import tile_fit, tile_vectors
from surfing.single_rail.test_tile_check import fixture


class TileFitTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.trial = Path(temp.name)
        self.samples = {}
        for role, rows in tile_vectors.stimuli().items():
            if role == "holdout":
                continue
            folder = self.trial / role
            folder.mkdir()
            meta, time, volts = fixture([word for word, _ in rows])
            schedule = dict(period_ps=600, guard_ps=30, eval_width_ps=100,
                            phases_ps=[0, 600], widths_ps=[300, 300], eval_ps=[100, 700],
                            stages=[{key: stage[key] for key in
                                     ("min_eval_ps", "min_leaf_ps", "x_late_ps", "reset_late_ps")}
                                    for stage in meta["stages"]])
            meta.update(schedule=schedule, corner="tt", supply_v=1.8, temperature_c=25,
                        route_sha256={"design.spef": "route"})
            for pin, values in volts.items():
                if pin != "i(vdd)":
                    volts[pin] = [value * 1.8 for value in values]
            (folder / "meta.json").write_text(json.dumps(meta))
            self.samples[role] = time, volts
        (self.trial / "schedule.json").write_text(json.dumps(schedule))
        raw = patch.object(tile_fit, "read_raw",
                           side_effect=lambda path, stop: self.samples[path.parent.name])
        digest = patch.object(tile_fit, "payload_sha256", return_value="samples")
        raw.start()
        digest.start()
        self.addCleanup(raw.stop)
        self.addCleanup(digest.stop)

    def test_training_and_guard_repair(self):
        training = self.trial / "training"
        plan = tile_fit.fit(training, 600)
        self.assertEqual(set(plan["calibration"]["traces"]), {"training"})
        self.assertEqual(plan["guard_ps"], 30)
        self.assertEqual(len(plan["eval_ps"]), 2)
        self.assertGreater(min(plan["calibration"]["projected_safety_ps"].values()), 0)

        # One late transition on the fourth dot must move the common E edge.
        _, volts = self.samples["challenge"]
        data = volts["pin_d3_l0_34_d"]
        data[(1200 + 120) // 5] = .9
        repaired = tile_fit.fit_repair(self.trial, 600)
        traces = repaired["calibration"]["traces"]
        self.assertEqual(set(traces), {"training", "fresh", "challenge"})
        self.assertEqual(traces["challenge"]["errors"], {"d": 1})
        self.assertGreater(repaired["eval_ps"][0], plan["eval_ps"][0])
        data[(1200 + 190) // 5] = .9
        with self.assertRaisesRegex(ValueError, "no reliable D band"):
            tile_fit.fit_repair(self.trial)

    def test_initial_schedule_follows_the_dot_archive(self):
        route = self.trial / "route"
        route.mkdir()
        hashes = {"design.spef": "tile"}
        (route / "summary.json").write_text(json.dumps(dict(sha256=hashes)))
        design = self.trial / "design.json"
        design.write_text(json.dumps(dict(sha256={"lean2.tar.xz": "dot"})))
        self.assertEqual(tile_fit.initial(self.trial), tile_fit.initial())
        design.write_text(json.dumps(dict(sha256={"carry5.tar.xz": "dot"})))
        plan = tile_fit.initial(self.trial)
        self.assertEqual(plan["calibration"]["route_sha256"], hashes)
        self.assertEqual(plan["period_ps"], 1700)
        self.assertEqual(plan["guard_ps"], 30)

    def test_reject_mixed_sources_and_bad_output(self):
        folder = self.trial / "fresh"
        path = folder / "meta.json"
        meta = json.loads(path.read_text())
        for key, value in (("route_sha256", {"design.spef": "different"}),
                           ("words", [0] * len(meta["words"])), ("step_ps", 6)):
            with self.subTest(key=key):
                path.write_text(json.dumps(dict(meta, **{key: value})))
                with self.assertRaises(ValueError):
                    tile_fit.fit_repair(self.trial)
        path.write_text(json.dumps(meta))
        self.samples["fresh"][1]["sums39"][(1200 + 860) // 5] = .9
        with self.assertRaisesRegex(ValueError, "training burst has errors"):
            tile_fit.fit_repair(self.trial)
        with self.assertRaisesRegex(ValueError, "holdout"):
            tile_fit.fit_repair(self.trial / "holdout")


if __name__ == "__main__":
    unittest.main()
