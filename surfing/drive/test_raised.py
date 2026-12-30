"""Check the stronger data masters on the raised grid and after a refit."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from surfing.drive import raised
from surfing.drive.draw import draw
from surfing.drive.extract import extract
from surfing.drive.report import digest
from surfing.drive.resize import assignments, resize

HERE = raised.HERE


class RaisedDriveTest(unittest.TestCase):
    def test_cell_views(self):
        info = json.loads((HERE / "raised.json").read_text())
        self.assertEqual(info["technology_sha256"], json.loads((HERE / "layout.json").read_text())["technology_sha256"])
        self.assertEqual(info["lef_sha256"], digest(HERE / "raised.lef"))
        self.assertEqual(info["library_sha256"], digest(HERE / "raised.spice"))
        self.assertEqual(info["abutment"]["instances"], 48)
        self.assertEqual(info["abutment"]["items"], 0)
        library = (HERE / "raised.spice").read_text()
        cells = [raised.geometry(op, tier) for op in raised.OPS for tier in (2, 3, 4)]
        text = raised.layout.lef(cells)
        self.assertEqual(text, (HERE / "raised.lef").read_text())
        bounds = raised.cell_edges(text)
        self.assertEqual(set(bounds), set(info["cells"]))
        models = []
        for c in cells:
            op, strength = c.name.rsplit("_x", 1)
            base = draw(op, int(strength))
            self.assertEqual(bounds[c.name], (base.width, raised.HEIGHT, []))
            self.assertEqual(c.pins.keys(), base.pins.keys())
            self.assertEqual(c.pins["fast"][1], 2760)
            self.assertEqual({k: v[0] for k, v in c.pins.items()}, {k: v[0] for k, v in base.pins.items()})
            row = info["cells"][c.name]
            self.assertEqual(row["clearance_nm"], raised.clearance(c))
            self.assertEqual(row["drc_errors"], 0)
            self.assertEqual(row["access_errors"], 0)
            self.assertEqual(row["area_um2"], c.width * raised.HEIGHT / 1e6)
            self.assertEqual(row["geometry_sha256"], sha256(c.script().encode()).hexdigest())
            model, fingers, caps = extract(op, int(strength), library)
            self.assertEqual((fingers, caps), (row["fingers"], row["capacitors"]))
            models.append(model)
        self.assertEqual("".join(models), library)

    def test_gate_cost(self):
        plan = json.loads((HERE / "raised_plan.json").read_text())
        route = json.loads((HERE.parent / "wires/full_raised.json").read_text())
        self.assertEqual(plan["sha256"], {k: route["sha256"][k] for k in plan["sha256"]})
        self.assertEqual(plan["raised_sha256"], digest(HERE / "raised.lef"))
        self.assertEqual(plan["changed"], 408)
        self.assertEqual(plan["above_tested_load"], 2)
        self.assertEqual(plan["gates"], sum(plan["counts"].values()))
        dimensions = raised.cell_edges((HERE / "raised.lef").read_text())
        before, after = 0, 0
        for name, count in plan["counts"].items():
            op, tier = name.rsplit("_x", 1)
            width = route["widths"][op]*460
            before += width*count
            after += (width if tier == "1" else dimensions[name][0])*count
        self.assertEqual(plan["original_logic_um2"], before*raised.HEIGHT/1e6)
        self.assertEqual(plan["resized_logic_um2"], after*raised.HEIGHT/1e6)
        self.assertEqual(plan["added_logic_um2"], (after-before)*raised.HEIGHT/1e6)

    def test_fixed_strengths(self):
        # The first load is now light and the second now heavy. Keep the
        # placed strengths even when both would cross a sizing threshold.
        graph = dict(cells={}, nets={}, data_drive={"xg4": 3}, physical_kinds={"xg4": "sbuf_x3", "xg5": "sbuf"},
                     data_sha256=digest(HERE / "raised.lef"))
        rc = {}
        deck = '.include "dual.spice"\n'
        for gate, load in ((4, 1), (5, 51)):
            name = f"xg{gate}"
            pins = {"yt": f"t{gate}", "yf": f"n{gate}"}
            graph["cells"][name] = ["sbuf", pins]
            for pin, net in pins.items():
                graph["nets"][net] = {name+":"+pin: "output", "sink:"+net: "input"}
                rc[net] = {"cap_ff": load}
            deck += f"Xg{gate} at af f{gate} t{gate} n{gate} vdd sbuf\n"
        with TemporaryDirectory() as temp:
            route = Path(temp)
            (route / "rc.json").write_text(json.dumps(rc))

            def prepare():
                (route / "graph.json").write_text(json.dumps(graph))
                hashes = {name: digest(route / name) for name in ("graph.json", "rc.json")}
                hashes["routed.spef"] = "route"
                (route / "results.json").write_text(json.dumps(dict(sha256=hashes)))
                ann = dict(graph_sha256=hashes["graph.json"], spef_sha256="route", routed_data={"xg4": 3})
                return dict(deck=deck, annotation=ann, libs=["cells/dual.spice"])

            d = prepare()
            schematic = resize(d, route)
            self.assertIn("n4 vdd drive_sbuf strength=3", schematic["deck"])
            self.assertIn("n5 vdd sbuf", schematic["deck"])
            layout = resize(d, route, extracted=True)
            self.assertEqual(layout["annotation"]["routed_data"], graph["data_drive"])
            self.assertIn("n4 vdd sbuf_x3", layout["deck"])
            self.assertIn("n5 vdd sbuf", layout["deck"])
            self.assertIn(".subckt sbuf_x3 ", layout["cell_files"]["raised_sized.spice"])
            self.assertEqual(layout["annotation"]["drive_sha256"], digest(HERE / "raised.spice"))
            self.assertEqual(d["deck"], deck)
            with self.assertRaises(ValueError):
                resize(layout, route)
            d["annotation"]["routed_data"] = {}
            with self.assertRaisesRegex(ValueError, "annotation"):
                resize(d, route)
            graph["data_sha256"] = "wrong"
            with self.assertRaisesRegex(ValueError, "abstract"):
                resize(prepare(), route)
            graph["physical_kinds"]["xg4"] = "sbuf_x2"
            with self.assertRaisesRegex(ValueError, "master"):
                assignments(graph, rc)
            graph["data_drive"]["xg4"] = 1
            with self.assertRaisesRegex(ValueError, "strengths"):
                assignments(graph, rc)

if __name__ == "__main__":
    unittest.main()
