"""Check measured repair selection and single-attempt qualification offline."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.single_rail import generic_repair as repair
from surfing.wires.report import digest


class RepairTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / "repair"
        self.out.mkdir()
        self.source = self.root / "search"
        self.parent = self.source / "physical/attempt_1"
        self.parent.mkdir(parents=True)
        self.interface = dict(top="kernel")
        self.weights = [2, 1, 1]
        self.parent_result = dict(route_sha256={"mapped.v": "parent"})
        (self.parent / "proof.json").write_text("{}")
        (self.parent / "physical.json").write_text(json.dumps(self.parent_result))

    def test_no_edit_when_target_already_fits(self):
        report = dict(target_ps=700, baseline_ps=690, selected=None)
        with patch.object(repair, "_edits") as edits:
            result = repair._select({}, None, {}, dict(fitted={"min_period_ps": 690}), [], report)
        edits.assert_not_called()
        self.assertIsNone(result)
        self.assertIsNone(report["selected"])

    def test_selects_best_projected_edit_only(self):
        design = dict(sha256={"mapped.v": "parent"}, cells=[])
        calibration = dict(fitted={"min_period_ps": 800})
        report = dict(target_ps=750, baseline_ps=800, selected=None, rejected=[], proposals=[])
        edits = [("larger", "a"), ("bad", "b"), ("smaller", "c"), ("late", "d")]
        costs = [dict(projected_ps=740, area_um2=20, energy_pj=1), ValueError("lost rail"),
                 dict(projected_ps=740, area_um2=18, energy_pj=1),
                 dict(projected_ps=810, area_um2=8, energy_pj=1)]
        with patch.object(repair.generic_cost, "timing", return_value=[]), \
                patch.object(repair, "_edits", return_value=edits), \
                patch.object(repair.generic_proof, "check"), \
                patch.object(repair.generic_proof, "_netlists", side_effect=lambda d: iter([("mapped.v", d)])), \
                patch.object(repair, "_projection", side_effect=costs):
            selected = repair._select(design, None, {}, calibration, [1, 3], report)
        self.assertEqual(selected, "c")
        self.assertEqual(report["selected"]["label"], "smaller")
        self.assertTrue(report["selected"]["meets_target"])
        self.assertEqual(report["rejected"], [dict(label="bad", error="lost rail")])
        self.assertEqual(len(report["proposals"]), 3)

    def plan(self):
        stage = self.out / "proposal"
        stage.mkdir()
        (stage / "mapped.v").write_text("child")
        (stage / "proof.json").write_text("{}")
        selected = dict(mapped_sha256=digest(stage / "mapped.v"), proof_sha256=digest(stage / "proof.json"))
        report = dict(candidate=str(self.parent), source=str(self.source), target_ps=750,
                      selected=selected, improved=True, physical=None, weights=self.weights,
                      calibration=dict(period_ps=750, **self.parent_result), interface=self.interface,
                      liberty="tt.lib", source_proof_sha256=digest(self.parent / "proof.json"))
        repair._write(self.out, report)
        return stage

    def test_changed_proof_stops_before_routing(self):
        stage = self.plan()
        (stage / "proof.json").write_text("changed")
        with patch.object(repair.generic_physical, "run") as route:
            with self.assertRaisesRegex(ValueError, "proposal changed"):
                repair.qualify(self.out)
        route.assert_not_called()

    def test_resume_routes_one_child_and_qualifies_at_the_target(self):
        stage = self.plan()
        child = self.out / "physical/attempt_0"
        child.mkdir(parents=True)
        (child / "mapped.v").write_bytes((stage / "mapped.v").read_bytes())
        source = (self.parent, {}, self.interface, [], self.weights)
        with patch.object(repair, "_source", return_value=source), \
                patch.object(repair.generic_physical, "_check_proof"), \
                patch.object(repair.generic_physical, "run", return_value=dict(ranked=[str(child)])) as route, \
                patch.object(repair.generic_tune, "run", return_value=dict(passed=True, period_ps=750)) as tune:
            result = repair.qualify(self.out)
            with self.assertRaisesRegex(ValueError, "untried"):
                repair.qualify(self.out)
        route.assert_called_once_with(self.out / "physical", [stage], routes=1, rtl=[],
                                      interface=self.interface, liberty=Path("tt.lib"),
                                      weights=self.weights, feedback=False)
        tune.assert_called_once_with(self.out / "qualify_0", child, interface=self.interface, period_ps=750)
        self.assertTrue(result["passed"])
        self.assertEqual(result, repair._read(self.out / "repair.json"))
