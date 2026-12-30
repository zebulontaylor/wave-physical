"""Offline checks of the saved transients, extracted devices and sizing rules."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.drive.draw import draw
from surfing.drive.extract import extract
from surfing.drive.report import FIELDS, SOURCES, digest
from surfing.drive.resize import OPS, resize, strength
from surfing.drive.sweep_load import CORNERS, VARIANTS, measure
from surfing.layout.cells import HEIGHT, surfing


class DriveTest(unittest.TestCase):
    def test_pulse_checks(self):
        y = [0, .2, 1., .8, 0., 0., 0.]
        z, h = [0.]*7, [1.]*7
        def pulse(wave=y, quiet=z, reset=h):
            return measure(range(7), [wave, quiet, h, h, h, reset], 1., 0)
        self.assertTrue(pulse()["valid"])
        self.assertEqual(pulse()["recovery_ps"], 4)
        self.assertFalse(pulse([0, .2, .89, .8, 0, 0, 0])["valid"])
        self.assertFalse(pulse(quiet=y)["valid"])
        self.assertFalse(pulse(reset=[1.]*6+[0.])["valid"])
        self.assertFalse(pulse([0, 1, 0, 0, 1, 0, 0])["valid"])
        self.assertIsNone(pulse(z)["delay_ps"])

    def test_layout(self):
        layout = json.loads((HERE / "layout.json").read_text())
        self.assertEqual(layout["library_sha256"], digest(HERE / "sized.spice"))
        self.assertEqual(layout["lef_sha256"], digest(HERE / "sized.lef"))
        self.assertEqual(layout["abutment"]["instances"], 48)
        self.assertEqual(layout["abutment"]["items"], 0)
        library = (HERE / "sized.spice").read_text()
        checked = []
        for op in OPS:
            for k in (2, 3, 4):
                geometry = draw(op, k)
                row = layout["cells"][geometry.name]
                self.assertEqual(row["drc_errors"], 0)
                self.assertEqual(row["geometry_sha256"], sha256(geometry.script().encode()).hexdigest())
                self.assertEqual(row["width_um"], geometry.width/1000)
                model, fingers, caps = extract(op, k, library)
                self.assertEqual((row["fingers"], row["capacitors"]), (fingers, caps))
                checked.append(model)
        self.assertEqual("".join(checked), library)
        with self.assertRaises(ValueError):
            extract("sbuf", 2, library.replace("w=1.5 ", "w=1.4 ", 1))

    def test_wire_substitution(self):
        self.assertEqual([strength(ff) for ff in (16.9, 17, 30, 30.1, 45, 45.1)], [1, 2, 2, 3, 3, 4])
        for ff in (-1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                strength(ff)
        graph = dict(cells={"xg4": ["sbuf", {"yt": "t4", "yf": "n4"}]},
                     nets={"t4": {"xg4:yt": "output", "xg5:at": "input"},
                           "n4": {"xg4:yf": "output", "xg5:af": "input"}})
        rc = {"t4": {"cap_ff": 1}, "n4": {"cap_ff": 43}}
        with TemporaryDirectory() as root:
            route = Path(root)
            for name, data in (("graph.json", graph), ("rc.json", rc)):
                (route / name).write_text(json.dumps(data))
            hashes = {file.name: digest(file) for file in route.iterdir()}
            hashes["routed.spef"] = "route-a"
            (route / "results.json").write_text(json.dumps({"sha256": hashes}))
            deck = '.include "dual.spice"\nXg4 at af f4 t4 n4 vdd sbuf\nRrc0 t4 pin5 7\n'
            d = dict(deck=deck, libs=["cells/dual.spice"],
                     annotation=dict(graph_sha256=hashes["graph.json"], spef_sha256="route-a"))
            schematic = resize(d, route)
            self.assertIn("vdd drive_sbuf strength=4", schematic["deck"])
            self.assertIn("Rrc0 t4 pin5 7", schematic["deck"])
            self.assertEqual(d["deck"], deck)
            with self.assertRaises(ValueError):
                resize(schematic, route)
            layout = resize(d, route, extracted=True)
            self.assertIn("vdd sbuf_x4", layout["deck"])
            self.assertIn(".subckt sbuf_x4", layout["cell_files"]["sized.spice"])
            d["annotation"]["spef_sha256"] = "route-b"
            with self.assertRaises(ValueError):
                resize(d, route)

    def test_saved_measurements(self):
        report = json.loads((HERE / "results.json").read_text())
        self.assertEqual(report["sha256"], {p: digest(HERE.parent / p) for p in SOURCES})
        self.assertEqual(tuple(report["fields"]), FIELDS)
        for corner in CORNERS:
            for variant in VARIANTS:
                sweep = report["corners"][corner][variant]
                rows = [dict(zip(FIELDS, values, strict=True)) for values in sweep["samples"]]
                self.assertEqual(sweep["passing"], sum(r["valid"] for r in rows))
                heavy = [row for row in rows if row["load_ff"] >= 17]
                self.assertEqual(len({(r["op"], r["load_ff"], r["phase_ps"]) for r in heavy}), 48)
                if variant.endswith("sized"):
                    self.assertTrue(all(r["valid"] for r in heavy))
                else:
                    self.assertTrue(any(not r["valid"] for r in heavy))
                for r in rows:
                    if r["valid"]:
                        self.assertGreaterEqual(r["peak_fraction"], .9)
                        self.assertLess(r["wrong_peak_fraction"], .5)
                        self.assertGreater(r["delay_ps"], 0)
                        self.assertGreater(r["width_ps"], 0)
                        self.assertGreater(r["recovery_ps"], r["delay_ps"] + r["width_ps"])
        for name, plan in report["routes"].items():
            route = json.loads((HERE.parent / "wires" / (name + ".json")).read_text())
            self.assertEqual(plan["sha256"], {k: route["sha256"][k] for k in plan["sha256"]})
            self.assertEqual(sum(plan["counts"].values()), 1936)
            self.assertEqual(plan["above_tested_load"], 0)
            before = after = changes = 0
            for op in OPS:
                counts = [plan["counts"].get(f"{op}_x{k}", 0) for k in range(1, 5)]
                self.assertEqual(sum(counts), route["counts"][op])
                changes += sum(counts[1:])
                width = surfing(op).width
                before += sum(counts)*width
                after += counts[0]*width + sum(counts[k-1]*draw(op, k).width for k in range(2, 5))
            self.assertEqual(plan["changed"], changes)
            self.assertEqual(plan["original_logic_um2"], before * HEIGHT / 1e6)
            self.assertEqual(plan["resized_logic_um2"], after * HEIGHT / 1e6)
            self.assertEqual(plan["added_logic_um2"], (after-before) * HEIGHT / 1e6)


if __name__ == "__main__":
    unittest.main()
