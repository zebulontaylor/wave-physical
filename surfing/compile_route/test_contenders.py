"""Exercise cross-graph matching and both training interfaces offline."""

import unittest
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from unittest.mock import patch

from surfing.compile_route import contenders as c
from surfing.compile_route.route import write
from surfing.compile_route.test_search import candidate
from surfing.wires.report import digest

ROOT = Path(__file__).resolve().parent


class TrainingRecords(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name)

    def test_direct_frozen_read(self):
        src = ROOT / "evidence/search"
        for name in ("plan.json", "selection.json"):
            copyfile(src / name, self.path / name)
        work = self.path / "training_640_320_70"
        work.mkdir()
        copyfile(src / "train_640.json", work / "results.json")
        selected = c.read(self.path / "selection.json")
        train = {
            "code": selected["code"],
            "delay_ps": selected["delay_ps"],
            "check": selected["attempts"][0]["check"],
            "plan_sha256": digest(self.path / "plan.json"),
        }
        evaluate = {
            "folder": work.name,
            "results_sha256": digest(work / "results.json"),
            "selection_sha256": digest(self.path / "selection.json"),
        }
        result, margins, read, _ = c.direct(self.path, {"evaluate": evaluate, "train": train})
        self.assertEqual(read, 1070)
        self.assertEqual(min(margins), 72.711)
        self.assertEqual(result["errors"], {})
        train["code"] += 1
        with self.assertRaisesRegex(ValueError, "training read"):
            c.direct(self.path, {"evaluate": evaluate, "train": train})

    def test_registered_estimated_and_extracted(self):
        work = self.path / "registered"
        work.mkdir()
        for name in ("estimated-add8-balanced", "routed-small_hd-balanced"):
            src = ROOT.parent / "compile_io/evidence" / name
            frozen = c.read(src / "frozen.json")
            last = frozen["training"]
            stage = work / last["path"]
            stage.mkdir(exist_ok=True)
            copyfile(src / last["path"] / "results.json", stage / "results.json")
            copyfile(src / "frozen.json", work / "frozen.json")
            plan = {
                "passed": True,
                "errors": {},
                "holdout": None,
                "selected": frozen["schedule"],
                "trials": [{}, last],
                "frozen_sha256": digest(work / "frozen.json"),
            }
            write(work / "schedule.json", plan)
            stages = {"registered": {"schedule_sha256": digest(work / "schedule.json")}}
            report, margins, read, _ = c.clocked(self.path, stages)
            self.assertEqual(
                report["annotation"]["mode"], "estimated" if name.startswith("est") else "extracted"
            )
            self.assertGreater(min(margins), 0)
            self.assertEqual(read, last["read_ps"])
            plan["holdout"] = {"passed": True}
            write(work / "schedule.json", plan)
            stages["registered"]["schedule_sha256"] = digest(work / "schedule.json")
            with self.assertRaisesRegex(ValueError, "training-only"):
                c.clocked(self.path, stages)

    def test_holdout_stage_ineligible_before_reading_reports(self):
        write(self.path / "run.json", {"status": "pass", "completed": "holdout", "stages": {}})
        with self.assertRaisesRegex(ValueError, "training-only"):
            c.inspect(self.path)

    def test_compare_implementations_and_reject_mixing(self):
        a = {"step_ps": 5, "vectors_sha256": "burst", "routed": True}
        first = candidate(area=108.0), a, {"clock.py": "v1"}
        second = candidate(area=95.0), a, {"clock.py": "v1", "energy.py": "v1"}
        with patch.object(c, "inspect", side_effect=[first, second]):
            report = c.compare(["a", "b"])
        self.assertEqual(report["winner"], 1)
        for change in ({"routed": False}, {"vectors_sha256": "other"}, {"step_ps": 2.5}):
            with (
                patch.object(c, "inspect", side_effect=[first, (second[0], dict(a, **change), second[2])]),
                self.assertRaisesRegex(ValueError, "differs"),
            ):
                c.compare(["a", "b"])
        with (
            patch.object(c, "inspect", side_effect=[first, (second[0], a, {"clock.py": "v2"})]),
            self.assertRaisesRegex(ValueError, "compiler changed"),
        ):
            c.compare(["a", "b"])
