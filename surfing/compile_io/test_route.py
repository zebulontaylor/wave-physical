"""Check the registered compiler entry point and its measured route evidence."""

import json
import os
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.compile_io import pressure, route
from surfing.compile_io.test_interface import rows, wires
from surfing.compile_route import detours, guide_screen
from surfing.compile_route.planner import Recipe
from surfing.wires.report import group


class GenericRoute(unittest.TestCase):
    def test_failed_bank_preserves_reason_and_attempt_directory(self):
        with TemporaryDirectory() as root, patch.object(route, "prepare", side_effect=route.NoFit("full")), \
                patch.object(route.execute, "_invoke") as launch:
            path = Path(root)/"plan"
            with self.assertRaisesRegex(ValueError, "attempt 2 failed"):
                route.run(path, None, None, attempts=2)
            for index in (1, 2):
                report = path/"attempts"/str(index)/"plan"/"placement_failure.json"
                self.assertEqual(json.loads(report.read_text()), {"failure":"NoFit", "error":"full"})
            with self.assertRaisesRegex(ValueError, "fresh route directory"):
                route.run(path, None, None)
            launch.assert_not_called()

    def test_paired_pressure_keeps_both_peak_loads(self):
        old = [dict(net="first", extracted_ff=10), dict(net="second", extracted_ff=9)]
        new = [dict(net="second", extracted_ff=12), dict(net="first", extracted_ff=8)]
        result = pressure._pairs(old, new, 1)
        self.assertEqual((result["increased"], result["decreased"]), (1, 1))
        self.assertEqual([row["delta_ff"] for row in result["heaviest"]], [-2, 3])
        self.assertEqual(result["heaviest"][1]["trial"]["rank"], 1)
        self.assertRaises(ValueError, pressure._pairs, old, new[:-1], 1)
        self.assertRaises(ValueError, pressure._pairs, old, new+new, 1)

    def test_measured_loads_bind_a_single_placement(self):
        with self.assertRaisesRegex(ValueError, "--attempts 1"):
            route.run(None, None, None, wire_control=Path("prior"), attempts=2)

    def test_driver_names(self):
        for name in ("sp0", "k0_sp1", "spine", "sp17_0", "sp17_1", "spine17"):
            self.assertEqual(group(name), "spine_driver")
        self.assertRaises(ValueError, group, "sp1_2")

    @unittest.skipUnless(os.environ.get("SKY130HD"), "HD cell footprints require SKY130HD")
    def test_inputs_only_replay_in_external_directory(self):
        with TemporaryDirectory() as root, patch.object(route.core.Seed, "refine"), \
                patch.object(route.execute, "_invoke") as spawn:
            path = Path(root)/"a registered block"
            graph = wires(9)
            lower = Path(root)/"sample.json"
            lower.write_text(json.dumps(graph))
            vectors = Path(root)/"train.hex"
            vectors.write_text("".join(f"{x:x} {y:x}\n" for x, y in rows(graph)))
            recipe = Recipe(seed=15)
            route.run(path, lower, vectors, recipe=recipe, inputs_only=True, attempts=2)
            route.check(path, lower, vectors, recipe=recipe)
            report = pressure.analyze(path)
            self.assertEqual(report["stage"], "placement")
            self.assertNotIn("extracted_ff", report["families"]["data"])
            self.assertEqual((path/"training.hex").read_bytes(), vectors.read_bytes())
            self.assertIn("-signal met1-met5", (path/"route.tcl").read_text())
            self.assertRaises(ValueError, route.check, path, lower, vectors, recipe=Recipe(seed=17))
            self.assertRaises(ValueError, route.check, path, lower, vectors, hardware=True)
            (path/"placement.tcl").write_text("")
            self.assertRaises(ValueError, route.check, path, lower, vectors, recipe=recipe)
            spawn.assert_not_called()

    def test_registered_accounting(self):
        folder = Path(__file__).resolve().parent
        for top in ("small_hd_wave", "add8_wave"):
            with self.subTest(top=top):
                report = json.loads((folder/f"evidence/routes/{top}.json").read_text())
                core = json.loads((folder.parent/f"compile_route/evidence/routes/{top}_place.json").read_text())
                data = report["annotation"]
                self.assertTrue(report["routed"] and data["coupled"])
                self.assertFalse(report["router_violations"] or report["clearance"]["violations_nm"])
                self.assertFalse(data["ideal"])
                self.assertEqual(report["sha256"]["routed.spef"], data["spef_sha256"])
                self.assertEqual(report["sha256"]["graph.json"], data["graph_sha256"])
                self.assertEqual(report["results_sha256"], data["results_sha256"])
                self.assertEqual(data["connected_pins"]+report["ports"],
                                 report["sink_pins"]+report["routed_nets"]+len(report["unloaded"]))
                self.assertEqual(report["physical_cells"], core["physical_cells"]+sum(data["hd_cells"].values()))
                self.assertEqual(data["core_cell_area_um2"], core["cell_area_um2"])
                self.assertEqual(report["cell_area_um2"], round(sum(report["occupied_um2"].values()), 4))
                self.assertEqual(report["occupied_um2"]["boundary"], data["boundary_area_um2"])
                self.assertEqual(report["sites_per_row"], core["sites_per_row"])
                self.assertEqual(data["nets"], report["routed_nets"]+len(report["unloaded"]))

    def _replay(self, work, name):
        evidence = Path(__file__).resolve().parent/"evidence"/"routes"
        with tarfile.open(evidence/f"{name}.tar.xz") as archive:
            # Only ordinary files from the expected design belong in the replay.
            for item in archive:
                path = Path(item.name)
                self.assertEqual(path.parts[0], name)
                self.assertNotIn("..", path.parts)
                if item.isdir():
                    continue
                self.assertTrue(item.isfile())
                dest = Path(work)/path
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(archive.extractfile(item).read())
        folder = Path(work)/name
        self.assertEqual((folder/"audit.json").read_bytes(), (evidence/f"{name}.json").read_bytes())
        self.assertEqual((folder/"execution.json").read_bytes(),
                         (evidence/f"{name}_execution.json").read_bytes())
        actual = pressure.analyze(folder)
        self.assertEqual(actual, json.loads((evidence/f"{name}_pressure.json").read_text()))
        self.assertTrue(all(row["extracted_ff"] for row in actual["families"].values()))
        report, snapshot = detours.report(folder)
        self.assertEqual(report, json.loads((evidence/f"{name}_detours.json").read_text()))
        forecast = guide_screen.predict(folder, 50)
        recorded = json.loads((evidence/f"{name}_screen.json").read_text())
        self.assertEqual(forecast, {k:v for k,v in recorded.items() if k not in ("outcome", "spef_sha256")})
        self.assertEqual(snapshot["spef_sha256"], recorded["spef_sha256"])
        if name == "rv32_exec":
            control = evidence.parents[2]/"compile_route/evidence/partition/rv32.json"
            reference = json.loads(control.read_text())
            self.assertEqual(report["eligible"], len(reference["repair"]["focus"]))
            self.assertEqual(snapshot["measured"], reference["measured"])
        return folder

    def test_registered_execution_block(self):
        """Verify the reference route and its failed first attempt with no PDK or router."""
        with TemporaryDirectory() as work:
            folder = self._replay(work, "rv32_exec")
            selected = route.recovery.verify(folder, Recipe(seed=37, optimize=True))
            self.assertEqual(selected.seed, 38)
            guided = self._replay(work, "rv32_guides")
            for name in ("placed.def", "route.guide"):
                self.assertEqual((folder/name).read_bytes(), (guided/name).read_bytes())
            record = Path(__file__).resolve().parent/"evidence/routes/rv32_guides_paired.json"
            self.assertEqual(pressure.compare(folder, guided, limit=2), json.loads(record.read_text()))
            feedback = self._replay(work, "rv32_feedback")
            self.assertNotEqual((folder/"placement.tcl").read_bytes(), (feedback/"placement.tcl").read_bytes())
            record = record.with_name("rv32_feedback_paired.json")
            self.assertEqual(pressure.compare(folder, feedback, limit=2), json.loads(record.read_text()))

    def test_weak_dot_rechecks_original_extraction(self):
        from surfing.registered_route.audit import supplies
        from surfing.wires.report import digest
        with TemporaryDirectory() as work:
            folder = self._replay(work, "dot4_tx2_weak")
            current = json.loads((folder/"execution.json").read_text())
            rejected = json.loads((folder/"failed_execution.json").read_text())
            attempts = json.loads((folder/"failed_attempts.json").read_text())
            self.assertEqual(attempts["status"], "failed")
            self.assertEqual(attempts["attempts"][-1]["sha256"]["execution.json"],
                             digest(folder/"failed_execution.json"))
            self.assertEqual(rejected["error"], "VSS rails do not follow all row edges")
            for key in ("input_manifest_sha256", "results_sha256", "acquired_utc", "released_utc"):
                self.assertEqual(current[key], rejected[key])
            for name in ("placed.def", "routed.def"):
                rails = supplies((folder/name).read_text())
                self.assertEqual(len(rails["VSS"]["extensions"]), 21)
                self.assertEqual({(e["left_nm"], e["right_nm"]) for e in rails["VSS"]["extensions"]},
                                 {(0, 570)})
                self.assertNotIn("extensions", rails["VDD"])
            route.execute.verify(folder)
            (folder/"failed_execution.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "original failure record"):
                route.execute.verify(folder)

    def test_weak_fec_routes(self):
        for name, nets, sinks in (("fec4_wave", 541, 833), ("fec_pow3_wave", 1125, 2026)):
            with self.subTest(name=name), TemporaryDirectory() as work:
                folder = self._replay(work, name)
                self.assertEqual(route.recovery.verify(folder, Recipe(seed=37, optimize=True)).seed, 37)
                report = json.loads((folder/"audit.json").read_text())
                self.assertEqual((report["router_violations"], report["routed_nets"],
                                  report["sink_pins"]), (0, nets, sinks))

    def test_increment_projection_precedes_extraction(self):
        evidence = Path(__file__).resolve().parent/"evidence"
        with TemporaryDirectory() as work:
            path = self._replay(work, "rv32_increment")
            prediction = json.loads((evidence/"increment/guide_prediction.json").read_text())
            self.assertEqual(guide_screen.predict(path, 50), prediction)
            result = guide_screen.predict(path, 50, compare=True)
            self.assertEqual(result, json.loads((evidence/"routes/rv32_increment_screen.json").read_text()))
            self.assertEqual(result["outcome"]["leaf"]["both"], 3)
            self.assertEqual(result["outcome"]["leaf"]["misses"], ["p2_6_l0"])

    def test_perimeter_feeds(self):
        with TemporaryDirectory() as root, patch.object(route.place, "validate", return_value={"rails": {}}), \
                patch.object(route, "supplies", return_value={}):
            path = Path(root)
            grid = "\nSPECIALNETS 2 ;\nrails\nEND SPECIALNETS"
            for item in ("placed", "routed"):
                (path/f"{item}.def").write_text(item + grid)
            with patch.object(route, "edge_supplies", side_effect=lambda x: {"stripe": x.splitlines()[0]}):
                self.assertEqual(route.validate(path, None, None, edge_grid=False), {"rails": {}})
                self.assertRaisesRegex(ValueError, "via counts changed", route.validate,
                                       path, None, None, edge_grid=True)
                (path/"routed.def").write_text("placed" + grid)
                self.assertEqual(route.validate(path, None, None, edge_grid=True),
                                 {"rails": {}, "edge_grid": {"stripe": "placed"}})
                (path/"routed.def").write_text("placed" + grid.replace("rails", "different rails"))
                self.assertRaisesRegex(ValueError, "supply geometry", route.validate,
                                       path, None, None, edge_grid=False)

    @unittest.skipUnless(os.environ.get("SKY130HD"), "HD cell footprints require SKY130HD")
    def test_mixed_guide_replay(self):
        with TemporaryDirectory() as work, patch.object(route.core.Seed, "refine"), \
                patch.object(route.execute, "_invoke") as launch:
            path = Path(work)/"output"
            lower, vectors = Path(work)/"graph.json", Path(work)/"words.hex"
            graph = wires(9)
            lower.write_text(json.dumps(graph))
            vectors.write_text("".join(f"{x:x} {y:x}\n" for x, y in rows(graph)))
            route.run(path, lower, vectors, inputs_only=True, guides=True, drt_iterations=32)
            self.assertTrue(json.loads((path/"recipe.json").read_text())["guides"])
            self.assertIn("mixed_guides.py", (path/"guides.tcl").read_text())
            self.assertIn("-droute_end_iter 32 ", (path/"route.tcl").read_text())
            route.check(path, lower, vectors, guides=True, drt_iterations=32)
            self.assertRaises(ValueError, route.check, path, lower, vectors, guides=True)
            self.assertRaises(ValueError, route.check, path, lower, vectors, drt_iterations=32)
            (path/"mixed_guides.py").write_text("")
            self.assertRaises(ValueError, route.check, path, lower, vectors, guides=True, drt_iterations=32)
            launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
