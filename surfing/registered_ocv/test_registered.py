"""Replay the published Hamming mismatch and split-threshold cases as controls."""

from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.registered_ocv import HERE, audit, nominal, read, schedule
from surfing.registered_ocv.__main__ import execute

SOURCE = HERE.parent / "compile_io/evidence/routed-small_hd-balanced"
OCV = HERE.parent / "compile_ocv"


class Replay(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "registered"
        self.work = self.root.parent / "ocv"
        copytree(SOURCE, self.root)
        copytree(OCV / "pins", self.work / "pins")
        copyfile(OCV / "registered.json", self.work / "summary.json")

    def test_holdout_controls(self):
        result = audit(self.root, self.work)
        self.assertEqual(result["bits"], 64)
        self.assertFalse(result["passed"])
        self.assertTrue(result["trials"]["mm1"]["passed"])
        for label in ("d25", "t25"):
            check = result["trials"][label]
            self.assertFalse(check["passed"])
            self.assertEqual(check["electrical"], "pass")
            self.assertEqual(check["wrong_bits"], [0, 0, 0])
        self.assertEqual(result["trials"]["t25"]["post_ps"], 6.113)

    def test_refuse_rejected_nominal_before_device_probe(self):
        path = self.root / "schedule.json"
        original = read(path)
        with patch("surfing.registered_ocv.__main__.runner.run") as simulate:
            for key, value in (
                ("balance", False),
                ("holdout", None),
                ("passed", False),
                ("frozen_sha256", "changed"),
            ):
                schedule.save(path, dict(original, **{key: value}))
                with self.assertRaises(ValueError):
                    execute(self.root, self.work, None, None, False)
            simulate.assert_not_called()

    def test_no_estimated_wiring(self):
        frozen = self.root / "frozen.json"
        cfg = read(frozen)
        cfg["annotation"]["mode"] = "estimated"
        path = self.root / "schedule.json"
        schedule.save(path, dict(read(path), frozen_sha256=schedule.save(frozen, cfg)))
        with self.assertRaisesRegex(ValueError, "extracted"):
            nominal(self.root)

    def test_no_clock_or_profile_change(self):
        path = self.work / "summary.json"
        original = read(path)
        for key, value in (
            ("period_ps", 660),
            ("profile", "weak"),
            ("read_ps", 2200),
            ("spef_sha256", "changed"),
        ):
            schedule.save(path, dict(original, **{key: value}))
            with self.assertRaises(ValueError):
                audit(self.root, self.work)

    def test_reject_duplicate_device_measurements(self):
        path = self.work / "summary.json"
        data = read(path)
        variants = data["trials"]
        variants["t25"]["model"] = variants["d25"]["model"]
        schedule.save(path, data)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            audit(self.root, self.work)

    def test_changed_capture_or_reserve(self):
        path = self.work / "summary.json"
        data = read(path)
        data["trials"]["t25"]["widths_ps"]["325"]["launch_reserve_met"] = True
        schedule.save(path, data)
        with self.assertRaisesRegex(ValueError, "reserve"):
            audit(self.root, self.work)
        copyfile(OCV / "registered.json", path)
        copyfile(self.work / "pins/mm1.json", self.work / "pins/d25.json")
        with self.assertRaisesRegex(ValueError, "pin events"):
            audit(self.root, self.work)
