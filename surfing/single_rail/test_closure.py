"""Check route feedback, failed candidates and score provenance without OpenROAD."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.single_rail import closure, map as mapper, optimize, route, window_fit
from surfing.wires.report import digest


LIBERTY = Path(os.getenv("SKY130HD", route.OPENROAD / "test/sky130hd")) / mapper.TT
TOOLS = LIBERTY.is_file() and all(shutil.which(cmd) for cmd in ("sta", "yosys", "yosys-abc"))


class ClosureTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "source"
        with tarfile.open(optimize.P24) as archive:
            archive.extractall(self.source)
        self.out = self.root / "closure"

    def test_saved_route_hashes(self):
        platform = closure._read(self.source / "route/summary.json")["platform_sha256"]
        summary = closure._audit(self.source, platform)
        self.assertEqual(summary["cell_counts"][mapper.RELAY], 25)
        with self.assertRaisesRegex(ValueError, "platform"):
            closure._audit(self.source, {})
        with (self.source / "route/design.spef").open("a") as stream:
            stream.write("\n")
        with self.assertRaisesRegex(ValueError, "design.spef"):
            closure._audit(self.source, platform)

    def test_trace_feedback_checks_both_banks(self):
        schedule = dict(eval_width_ps=155, guard_ps=30, stages=[
            dict(relays=[dict(name="first", slack_ps=dict(setup=100, hold=200))]),
            dict(relays=[dict(name="last", slack_ps=dict(setup=300, hold=400, clear=50))])])
        fit = dict(min_period_ps=1200, period_ps=1200, guard_ps=30, eval_ps=[1300, 2100],
                   phases_ps=[1200, 2000], widths_ps=[1000, 700],
                   stages=[dict(relays={"first": [1290, -140]}),
                           dict(relays={"last": [770, 98]})],
                   calibration=dict(route_sha256={"mapped.v": "exact"}, corner="tt"))
        row = dict(wiring="extracted", route_sha256={"mapped.v": "exact"})
        with patch.object(window_fit, "fit", return_value=fit):
            adjusted = closure._project(self.source, row, schedule, trace=self.root)
            self.assertEqual(row["projected_period_ps"], 1200)
            self.assertEqual(adjusted["stages"][0]["relays"][0]["slack_ps"], dict(setup=10, hold=40))
            self.assertEqual(adjusted["stages"][1]["relays"][0]["slack_ps"]["hold"], 2)
            self.assertEqual(schedule["stages"][0]["relays"][0]["slack_ps"]["setup"], 100)
            closure._plans(self.source, True, True, adjusted)
            plan = closure._read(self.source / "wave_route.json")
            self.assertGreater(plan["relay_weights"]["last"], plan["relay_weights"]["first"])
            self.assertEqual(plan["mapped_sha256"], digest(self.source / "mapped.v"))
            fit["calibration"]["corner"] = "ss"
            with self.assertRaisesRegex(ValueError, "TT feedback"):
                closure._project(self.source, row, schedule, trace=self.root)

    def test_guard_and_fresh_output(self):
        with self.assertRaisesRegex(ValueError, "search limits"):
            closure.optimize([self.source], self.out, LIBERTY, replay=True, guard_ps=29)
        with self.assertRaisesRegex(ValueError, "cover all seeds"):
            closure.optimize([self.source], self.out, LIBERTY, route_budget=0)
        with self.assertRaisesRegex(ValueError, "one replay round"):
            closure.optimize([self.source], self.out, LIBERTY, proposal_file=self.root / "edits.json")
        self.assertFalse(self.out.exists())

    @unittest.skipUnless(TOOLS, "needs the SKY130HD platform, OpenSTA, Yosys and ABC")
    def test_replay_archives_proposals_without_routing(self):
        with patch.object(closure, "_route") as launch:
            result = closure.optimize([self.source], self.out, LIBERTY, replay=True,
                                      moves_per_parent=2, wave_route=True)
        launch.assert_not_called()
        self.assertEqual(result["routes_used"], 0)
        self.assertEqual(result["best"], "seed000")
        self.assertEqual(result["variants"][0]["wiring"], "extracted")
        self.assertEqual(result["variants"][0]["relays"], [15, 10])
        self.assertEqual(len(result["proposed"]), 2)
        child = self.out / result["proposed"][0]["variant"]
        self.assertFalse((child / "route").exists())
        self.assertTrue((child / "estimated_schedule.json").is_file())
        self.assertTrue((child / "wave_route.json").is_file())
        self.assertEqual(result, json.loads((self.out / "closure.json").read_text()))
        with self.assertRaises(FileExistsError):
            closure.optimize([self.source], self.out, LIBERTY, replay=True)

    @unittest.skipUnless(TOOLS, "needs the SKY130HD platform, OpenSTA, Yosys and ABC")
    def test_replay_checks_recorded_mapping(self):
        archived = closure._read(optimize.P24.parent / "estimates/closure.json")
        original = archived["proposed"][0]
        changed = dict(archived["proposed"][1], mapped_sha256="stale")
        saved = self.root / "edits.json"
        route.write_json(saved, dict(variants=archived["variants"], proposed=[original, changed]))
        with patch.object(optimize, "propose") as generate, patch.object(closure, "_route") as launch:
            result = closure.optimize([self.source], self.out, LIBERTY, replay=True,
                                      proposal_file=saved, eval_width_ps=138)
        generate.assert_not_called()
        launch.assert_not_called()
        self.assertEqual(result["proposed"][0]["mapped_sha256"], original["mapped_sha256"])
        self.assertEqual(result["rejected"][0]["error"], "recorded edit produced a different mapping")

    @unittest.skipUnless(TOOLS, "needs the SKY130HD platform, OpenSTA, Yosys and ABC")
    def test_failed_route_consumes_budget_and_preserves_seed(self):
        failure = subprocess.CalledProcessError(7, "route.py")
        with patch.object(closure, "_route", side_effect=failure) as launch:
            result = closure.optimize([self.source], self.out, LIBERTY, reuse=True, rounds=2,
                                      route_budget=1, moves_per_parent=2)
        launch.assert_called_once()
        self.assertEqual(result["routes_used"], 1)
        self.assertEqual(result["rejected"][0]["returncode"], 7)
        self.assertEqual(result["selected"], ["seed000"])
        self.assertTrue((self.out / result["best"] / "route/design.spef").is_file())

    @unittest.skipUnless(TOOLS, "needs the SKY130HD platform, OpenSTA, Yosys and ABC")
    def test_fresh_seed_uses_paired_estimates_for_both_hooks(self):
        with patch.object(closure, "_route", side_effect=ValueError("failed placement")):
            result = closure.optimize([self.source], self.out, LIBERTY, wave_route=True)
        seed = self.out / "seed000"
        self.assertIsNone(result["best"])
        self.assertEqual(result["rejected"][0]["error"], "failed placement")
        self.assertEqual(closure._read(seed / "estimate.json")["wiring"], "estimated")
        placement = closure._read(seed / "wave_place.json")
        routing = closure._read(seed / "wave_route.json")
        self.assertEqual(placement["relay_weights"], routing["relay_weights"])
        self.assertEqual([len(bank["relays"]) for bank in placement["bounds"]], [15, 10])
        self.assertEqual(routing["mapped_sha256"], digest(seed / "mapped.v"))
