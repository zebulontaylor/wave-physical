"""Check qualification and replay of a shared-input tile without starting ngspice."""

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.single_rail import tile_evidence, tile_fit, tile_run, tile_vectors
from surfing.single_rail.route import write_json


class TileRunTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.variant = Path(temp.name)
        self.trial = self.variant / "trial"
        self.schedule = tile_fit.initial()
        self.route = dict(core_area_um2=20000, cell_area_um2=9000, sha256={"design.spef": "test"})
        write_json(self.variant / "design.json", {"banks": [{"relays": 64}, {"relays": 40}]})
        inventory = patch.object(tile_run, "inventory", return_value=(self.route, {}))
        inventory.start()
        self.addCleanup(inventory.stop)

    def simulate(self, **options):
        def prepare(variant, schedule, folder, words):
            folder.mkdir()
            meta = dict(schedule=schedule, words=words, corner="tt", supply_v=1.8,
                        temperature_c=25, step_ps=5, interconnect={}, sha256={})
            write_json(folder / "meta.json", meta)
            return meta

        def measure(meta, raw_path, read_ps):
            sums = [tile_vectors.sums(word) for word in meta["words"]]
            return dict(verdict="pass", errors={}, read_ps=3200, fixed_read=read_ps is not None,
                        margin_ps=[50, 50], expected_words=sums, observed_words=sums,
                        occupied_pj=25, occupied_mw=15)

        with patch.object(tile_run.tile_spice, "prepare", side_effect=prepare), \
                patch.object(tile_run.tile_spice, "simulate") as simulate, \
                patch.object(tile_run.tile_check, "measure", side_effect=measure) as measure, \
                redirect_stdout(StringIO()):
            result = tile_run.run(self.variant, self.trial, self.schedule, **options)
        return result, simulate.call_count, [call.args[2] for call in measure.call_args_list]

    def test_training_read_is_fixed_on_all_later_bursts(self):
        training, count, reads = self.simulate(roles=("training",))
        self.assertEqual((training["verdict"], count, reads), ("training", 1, [None]))
        self.assertNotIn("gtiles_s", training)
        full, count, reads = self.simulate(resume=True)
        self.assertEqual((full["verdict"], count, reads), ("pass", 3, [None, 3200, 3200, 3200]))
        self.assertEqual(full["gtiles_s_mm2"], 1e9 / (20000 * self.schedule["period_ps"]))
        self.assertEqual(full["gtiles_s_mm2_cell"], 1e9 / (9000 * self.schedule["period_ps"]))
        measured, count, _ = self.simulate(measure_only=True)
        self.assertEqual(measured, full)
        self.assertEqual(count, 0)

    def test_resume_binds_the_schedule_and_all_four_results(self):
        self.simulate(roles=("training",))
        self.schedule["period_ps"] += 1
        with self.assertRaisesRegex(ValueError, "schedule differs"):
            self.simulate(resume=True)
        self.schedule["period_ps"] -= 1
        path = self.trial / "training/results.json"
        report = tile_run.read(path)
        report["observed_words"][0][3] ^= 1
        write_json(path, report)
        with self.assertRaisesRegex(ValueError, "measurement changed"):
            self.simulate(resume=True)

    def test_resume_measures_a_completed_transient_without_a_report(self):
        result, _, _ = self.simulate()
        path = self.trial / "holdout/results.json"
        path.unlink()
        with self.assertRaises(FileNotFoundError):
            self.simulate(measure_only=True)
        resumed, count, _ = self.simulate(resume=True)
        self.assertEqual(resumed, result)
        self.assertEqual(count, 0)
        self.assertEqual(tile_run.read(path), result["holdout"])

    def test_failure_stops_before_the_holdout(self):
        passed = dict(verdict="pass", read_ps=3200, errors={})
        failed = dict(verdict="fail", read_ps=3200, errors={"d": 1})
        with patch.object(tile_run, "burst", side_effect=[passed, passed, failed]) as burst, \
                redirect_stdout(StringIO()):
            result = tile_run.run(self.variant, self.trial, self.schedule)
        self.assertEqual(burst.call_count, 3)
        self.assertEqual(result["verdict"], "fail")
        self.assertNotIn("gtiles_s", result)
        self.assertNotIn("holdout", result)

    def test_archived_read_must_match_before_fresh(self):
        with self.assertRaisesRegex(ValueError, "differs from archived read"):
            self.simulate(expected_read_ps=3201)
        self.assertFalse((self.trial / "fresh").exists())

    def test_replay_selects_the_route_before_applying_a_read(self):
        lean = self.variant / "lean.json"
        split = self.variant / "split.json"
        (self.variant / "route").mkdir()
        summary = self.variant / "route/summary.json"
        write_json(lean, dict(route=self.route, schedule=self.schedule, read_ps=3857))
        split_route = dict(self.route, sha256={"design.spef": "split"})
        write_json(split, dict(route=split_route, schedule={"period_ps": 1700}, read_ps=3300))
        with patch.object(tile_evidence, "REPORT", lean), \
                patch.object(tile_evidence, "SPLIT_REPORT", split), \
                patch.object(tile_evidence, "read", side_effect=tile_run.read):
            write_json(summary, self.route)
            self.assertEqual(tile_run.replay(self.variant), (self.schedule, 3857))
            write_json(summary, split_route)
            self.assertEqual(tile_run.replay(self.variant), ({"period_ps": 1700}, 3300))
            faster = self.variant / "faster.json"
            write_json(faster, dict(route=split_route, schedule={"period_ps": 1550}, read_ps=3200))
            self.assertEqual(tile_run.replay(self.variant, faster), ({"period_ps": 1550}, 3200))
            with self.assertRaisesRegex(ValueError, "original route"):
                tile_run.replay(self.variant, lean)
            write_json(summary, dict(split_route, cell_area_um2=1))
            with self.assertRaisesRegex(ValueError, "original route"):
                tile_run.replay(self.variant)

    def test_rejects_skipped_bursts_or_stale_calibration(self):
        with self.assertRaisesRegex(ValueError, "consecutive"):
            self.simulate(roles=("training", "holdout"))
        self.schedule["calibration"]["route_sha256"] = {"design.spef": "different"}
        with self.assertRaisesRegex(ValueError, "same routed tile"):
            self.simulate()


if __name__ == "__main__":
    unittest.main()
