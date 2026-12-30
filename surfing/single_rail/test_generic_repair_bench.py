"""Keep repair selection tied to the first ranked layout and the requested period."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.single_rail import generic_bench as bench, generic_repair_bench as repair


class RepairBenchmarkTest(unittest.TestCase):
    def test_first_route_and_frozen_plan(self):
        with TemporaryDirectory() as tmp:
            source, out = Path(tmp) / "source", Path(tmp) / "repair"
            ranked = source / "dot4" / "physical"
            candidate = ranked / "attempt_1"
            candidate.mkdir(parents=True)
            bench._write(ranked / "physical.json", dict(ranked=[str(candidate), str(ranked / "attempt_0")]))
            bench._write(candidate / "interface.json", {})
            with patch.object(bench, "_ports"):
                self.assertEqual(repair._source("dot4", source / "dot4"), candidate)

            def plan(top, parent, folder, target):
                folder.mkdir()
                return dict(status="planned", candidate=str(candidate), selected={"label": "delay"})

            with patch.object(repair, "_plan", side_effect=plan):
                report = repair.run(source, out, ["dot4"], target_ps=1281)
                self.assertEqual(report["kernels"]["dot4"]["status"], "planned")
            with self.assertRaisesRegex(ValueError, "source, target or compiler"):
                repair.run(source, out, ["dot4"], target_ps=1280, resume=True, qualify=True)
            with self.assertRaisesRegex(ValueError, "already has"):
                repair.run(source, out, ["dot4"], target_ps=1281, resume=True)
            with self.assertRaisesRegex(ValueError, "requires a planned"):
                repair.run(source, out, ["mul8"], target_ps=1281, resume=True, qualify=True)

    def test_rejection_keeps_the_reserved_comparison_closed(self):
        record = {}
        trial = dict(passed=False, error="fixed-read holdout failed", launches=24)
        with patch.object(bench, "_comparison") as compare:
            repair._verify("dot4", Path("."), 1281, dict(passed=False, qualification=trial), record)
            self.assertEqual(record["status"], "fail")
            self.assertEqual(record["error"], trial["error"])
            compare.assert_not_called()

    def test_exact_target_required_before_replay(self):
        trial = dict(passed=True, candidate="child", period_ps=1282, target_ps=1281)
        with patch.object(bench, "_comparison") as compare:
            with self.assertRaisesRegex(ValueError, "exact target"):
                repair._verify("dot4", Path("."), 1281,
                               dict(passed=True, qualification=trial, child="child"), {})
            compare.assert_not_called()

    def test_fixed_replay_uses_only_the_proved_child(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            candidate = out / "child"
            (candidate / "route").mkdir(parents=True)
            (candidate / "mapped.v").write_text("candidate\n")
            bench._write(candidate / "route/summary.json", dict(cell_area_um2=25, core_area_um2=60))
            trial = dict(passed=True, candidate=str(candidate), period_ps=1281, target_ps=1281)
            result = dict(passed=True, qualification=trial, child=str(candidate))
            record = dict(selected={"mapped_sha256": bench.digest(candidate / "mapped.v")})
            with patch.object(bench, "checked_trial", return_value=(candidate, {}, trial, {})), \
                    patch.object(bench, "_comparison", return_value=dict(passed=False)) as compare:
                repair._verify("dot4", out, 1281, result, record)
                self.assertEqual(record["status"], "fail")
                compare.assert_called_once_with(out / "comparison", candidate, {}, trial, {})
                record["selected"]["mapped_sha256"] = "bad"
                with self.assertRaisesRegex(ValueError, "proved proposal"):
                    repair._verify("dot4", out, 1281, result, record)
                self.assertEqual(compare.call_count, 1)


if __name__ == "__main__":
    unittest.main()
