"""Verify that layout ranking precedes probe calibration and comparison."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.single_rail import generic_probe_bench as runner


class ProbeBenchTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / "out"
        for category in ("official", "repair"):
            folder = self.root / category / "sample" / "physical"
            child = folder / "layout"
            child.mkdir(parents=True)
            entry = dict(candidate=str(child), cost=dict(area_um2=100), core_area_um2=200)
            runner.bench._write(child / "interface.json", {})
            runner.bench._write(child / "physical.json", entry)
            runner.bench._write(folder / "physical.json", dict(ranked=[str(child)], variants=[entry]))
            (folder.parent / "search.json").write_text("reserved")
        for name, value in (("TOPS", ("sample",)), ("_ports", lambda *_: None)):
            mock = patch.object(runner.bench, name, value)
            mock.start()
            self.addCleanup(mock.stop)

    def test_plan_uses_repaired_layout_or_first_ranked_original(self):
        with patch.object(runner.tuner, "run") as run:
            plan = runner.run(self.root, self.out, target_ps=1000, plan_only=True)
            self.assertEqual(plan["kernels"]["sample"]["source"], "repair")
            path = self.root / "repair/sample/physical/physical.json"
            runner.bench._write(path, dict(ranked=[], variants=[]))
            plan = runner.run(self.root, self.out, target_ps=1000, plan_only=True)
            self.assertEqual(plan["kernels"]["sample"]["source"], "official")
            self.assertFalse(self.out.exists())
            run.assert_not_called()

    def test_no_comparison_for_failed_independent_read(self):
        result = dict(passed=False, bursts=dict(independent=dict(passed=False)))
        with patch.object(runner.bench, "p30") as compare:
            with self.assertRaisesRegex(ValueError, "independent"):
                runner._postcheck(self.out, None, {}, result, {})
            compare.assert_not_called()
