"""Check edge access, area accounting, and the RV32 binding against the archived DEF."""

from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
from tempfile import TemporaryDirectory
import unittest

from surfing.compiled_macro import abstract, parent, views
from surfing.compiled_macro.__main__ import export
from surfing.wires.report import digest

SUMMARY = parent.HERE / "rv32.json"
ROUTE = parent.HERE.parent / "compile_io/evidence/routes/rv32_exec.tar.xz"


class Macro(unittest.TestCase):
    def test_pin_track_and_connection(self):
        text = "TRACKS X 230 DO 8 STEP 460 LAYER met2 ;"
        wire = ("met2", 160, 340, 300, 600)
        nets = {"d": ([], [wire])}

        def check(x, y):
            pins = {"d": ("met2", x, y, x + 140, y + 485)}
            return abstract.edges(text, (4000, 4000), pins, nets, {"met2": 140})

        positions, grid = check(160, 0)
        self.assertEqual(positions["d"]["edge"], "S")
        self.assertEqual(grid["X"], 460)
        self.assertRaisesRegex(ValueError, "off track", check, 165, 0)
        self.assertRaisesRegex(ValueError, "one edge", check, 160, 5)
        self.assertRaisesRegex(ValueError, "land", check, 620, 0)

    def test_metal_in_pin_band(self):
        ports = {"d": dict(layer="met2", rect_nm=(160, 0, 300, 485), depth_nm=485, edge="S")}
        nets = {"d": ([], [("met2", 160, 340, 300, 780)]),
                "other": ([], [("met2", 620, 110, 760, 780)])}
        obs = abstract.blockages((2000, 2000), ["met2"], ports, {}, nets, {})
        self.assertEqual(obs["met2"], [(0, 485, 2000, 2000), (620, 110, 760, 485)])
        nets["other"][1].append(("met2", 150, 110, 170, 780))
        self.assertRaisesRegex(ValueError, "overlap", abstract.blockages,
                               (2000, 2000), ["met2"], ports, {}, nets, {})

    def test_recessed_power(self):
        stripes = {"VDD": [("met5", 4000, 5000, 8000, 6600)]}
        nets = {"d": ([], [("met5", 0, 8000, 2000, 9600)])}
        access = abstract.supply_access(12000, stripes, nets, 1600)
        self.assertEqual(access, {"VDD": [(8000, 5000, 12000, 6600)]})
        obs = abstract.blockages((12000, 10000), ["met5"], {}, stripes, nets, access)
        self.assertIn((0, 0, 4000, 10000), obs["met5"])
        self.assertFalse(any(abstract.intersection(r, access["VDD"][0]) for r in obs["met5"]))

    def test_loads_and_pin_order(self):
        spec = json.loads(SUMMARY.read_text())
        with tarfile.open(ROUTE, "r:xz") as archive:
            def read(name):
                return archive.extractfile("rv32_exec/" + name).read()

            for name, expected in spec["route_sha256"].items():
                self.assertEqual(sha256(read(name)).hexdigest(), expected)
            g, rc = json.loads(read("graph.json")), json.loads(read("rc.json"))
            rc2, _ = abstract.extract(read("routed.spef").decode(), g["nets"])
            self.assertEqual(rc, rc2)
        rows = views.loads(g, rc)
        for control in ("clk", "clear"):
            self.assertEqual(rows[control], spec["clock" if control == "clk" else control])
        self.assertEqual(rows["clear"]["unknown_sinks"], 32)
        self.assertEqual(rows["clk"]["input_ff"]["tt"], 151.603)
        self.assertEqual(g["lower_sha256"], digest(parent.OP / "graph.json"))
        self.assertEqual(g["lower_sha256"], spec["lower_sha256"])
        source = json.loads((parent.OP / "graph.json").read_text())
        adapter = views.adapter(g["design"], len(source["launch"]), len(source["capture"]))
        self.assertEqual(sha256(adapter.encode()).hexdigest(), spec["views_sha256"]["adapter.v"])
        for corner in views.LIMITS:
            lib = views.liberty(g["design"], spec["footprint_um2"], rows, corner)
            self.assertEqual(sha256(lib.encode()).hexdigest(), spec["views_sha256"][corner + ".lib"])
            self.assertNotIn("timing (", lib)

    def test_no_second_data_bank(self):
        spec = json.loads(SUMMARY.read_text())
        core = json.loads((parent.RV / "timing/retimed/l1.json").read_text())["core"]
        mapped = spec["parent"]
        self.assertEqual(core["flops"] - mapped["controller_flops"], 65 + 32)
        self.assertEqual(mapped["validity_flops"], mapped["latency"] + 1)
        self.assertAlmostEqual(mapped["controller_cell_area_um2"] + spec["cell_area_um2"],
                               spec["total_cell_area_um2"])
        self.assertEqual(spec["footprint_um2"], spec["die_nm"][0] * spec["die_nm"][1] / 1e6)
        for path in (parent.CORE, parent.OP / "operation.sv", parent.OP / "operation.json",
                     parent.HERE / "rv32_bind.sv"):
            self.assertEqual(digest(path), mapped["sha256"][path.name])
        self.assertFalse(spec["timing_arcs"] or spec["parent_power_connected"])

    @unittest.skipUnless(os.environ.get("SKY130HD") and shutil.which("yosys"), "needs SKY130HD and Yosys")
    def test_build_and_reject_stale_views(self):
        with TemporaryDirectory() as tmp, tarfile.open(ROUTE, "r:xz") as archive:
            root = Path(tmp)
            route, out = root / "rv32_exec", root / "parent"
            for member in archive:
                name = Path(member.name)
                self.assertTrue(name.parts[0] == "rv32_exec" and ".." not in name.parts)
                if member.isdir():
                    continue
                self.assertTrue(member.isfile())
                dest = root / name
                dest.parent.mkdir(exist_ok=True, parents=True)
                dest.write_bytes(archive.extractfile(member).read())
            export(route, parent.OP / "graph.json", Path(os.environ["SKY130HD"]), out, rv32=True)
            self.assertEqual((out / "summary.json").read_bytes(), SUMMARY.read_bytes())
            if shutil.which("sta"):
                run = subprocess.run(["sta", "-threads", "1", "-no_init", "-exit", "link.tcl"],
                                     cwd=out, text=True, capture_output=True, check=True)
                self.assertIn("Linked 65 inputs and 32 outputs", run.stdout)
            design = json.loads((out / "mapped.json").read_text())["modules"][parent.TOP]
            pins = design["cells"]["u_exec"]["connections"]
            pins["ext1"], pins["ext0"] = pins["ext0"], pins["ext1"]
            self.assertRaisesRegex(ValueError, "misordered", parent.verify_mapping, design,
                                   json.loads(SUMMARY.read_text())["macro"], 1)
            (route / "routed.def").write_text("")
            self.assertRaisesRegex(ValueError, "routed.def", export, route, parent.OP / "graph.json",
                                   Path(os.environ["SKY130HD"]), root / "bad")


if __name__ == "__main__":
    unittest.main()
