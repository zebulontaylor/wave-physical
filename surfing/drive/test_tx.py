"""Offline checks of transmitter sizing, layout and matched cone evidence."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from surfing.drive.draw_tx import check_tx, draw
from surfing.drive import draw_wide
from surfing.drive.resize import resize
from surfing.drive.tx import HERE, resize_tx, select
from surfing.drive.tx_results import digest


class TransmitterTest(unittest.TestCase):
    def test_width_variants(self):
        for op, raised in (("sbuf", False), ("sbuf", True), ("sxor", False), ("sxor", True)):
            stem = "w"+op+("_raised" if raised else "")
            info = json.loads((HERE / (stem+".json")).read_text())
            cell = draw_wide.draw(raised, op)
            self.assertEqual(info["geometry_sha256"], sha256(cell.script().encode()).hexdigest())
            self.assertEqual(info["schematic_sha256"], digest(draw_wide.SCHEMATIC))
            model, abstract = (HERE / (stem+suffix) for suffix in (".spice", ".lef"))
            self.assertEqual(info["library_sha256"], digest(model))
            self.assertEqual(info["lef_sha256"], digest(abstract))
            base = "raised.lef" if raised else "cells.lef"
            macro = abstract.read_text().split("\n", 1)[1].removesuffix("END LIBRARY\n")
            self.assertIn(macro.replace(" w"+op, " "+op), (HERE.parent / "layout" / base).read_text())
            text = model.read_text()
            self.assertEqual(draw_wide.check_wide(text, op), (text, info["fingers"], info["capacitors"]))
            self.assertEqual(info["drc_errors"], 0)
            check = json.loads((HERE / (stem+"_abut.json")).read_text())
            self.assertEqual((check["instances"], check["items"]), (8, 0))
            self.assertEqual(check["geometry_sha256"][cell.name], info["geometry_sha256"])
            tx = json.loads((HERE / "tx_layout.json").read_text())
            self.assertEqual(check["geometry_sha256"]["surf_tx_drive"], tx["geometry_sha256"])

    def test_layout(self):
        info = json.loads((HERE / "tx_layout.json").read_text())
        for name, expected in info["sha256"].items():
            self.assertEqual(digest(HERE / name), expected)
        cell = draw()
        self.assertEqual(info["geometry_sha256"], sha256(cell.script().encode()).hexdigest())
        self.assertEqual(info["width_um"], cell.width/1000)
        self.assertEqual(info["drc_errors"], 0)
        model = (HERE / "tx_layout.spice").read_text()
        self.assertEqual(check_tx(model), (model, info["fingers"], info["capacitors"]))

    def test_selection(self):
        graph = dict(cells={"xtx0": ["surf_tx", {"one": "t0", "zero": "n0"}],
                            "xtx1": ["surf_tx", {"one": "t1", "zero": "n1"}],
                            "xg2": ["sxor3", {}]}, nets={})
        rc = {}
        for i in (0, 1):
            for rail, pin in (("t", "one"), ("n", "zero")):
                key = rail+str(i)
                graph["nets"][key] = {f"xtx{i}:{pin}": "output", f"xg2:{key}": "input"}
                rc[key] = {"cap_ff": 27.51 if key == "n1" else 27.5}
        deck = ('.include "dual.spice"\n.include "io.spice"\n'
                'Xtx0 d0 f0 t0 n0 vdd surf_tx\nXtx1 d1 f1 t1 n1 vdd surf_tx\n'
                'Xg2 t0 n0 t1 n1 t0 n0 f2 t2 n2 vdd sxor3\n')
        with TemporaryDirectory() as temp:
            route = Path(temp)
            (route / "routed.spef").write_text("test")
            (route / "rc.json").write_text(json.dumps(rc))

            def prepare():
                (route / "graph.json").write_text(json.dumps(graph))
                hashes = {k: digest(route / k) for k in ("routed.spef", "rc.json", "graph.json")}
                (route / "results.json").write_text(json.dumps({"sha256": hashes}))
                ann = dict(graph_sha256=hashes["graph.json"], spef_sha256=hashes["routed.spef"])
                if "tx_drive" in graph:
                    ann["routed_tx"] = graph["tx_drive"]
                return dict(deck=deck, libs=["cells/dual.spice", "io/io.spice"], annotation=ann)

            original = prepare()
            with self.assertRaisesRegex(ValueError, "routed transmitter selection"):
                resize_tx(original, route, augment=True)
            schematic = resize_tx(resize(original, route), route)
            self.assertIn("n0 vdd surf_tx", schematic["deck"])
            self.assertIn("n1 vdd drive_tx", schematic["deck"])
            self.assertIn("n2 vdd sxor3", schematic["deck"])
            self.assertEqual(original["deck"], deck)
            with self.assertRaises(ValueError):
                resize_tx(schematic, route)

            # The physical selection wins even if rerouting flips the load order.
            graph.update(tx_drive=["xtx0"], physical_kinds={"xtx0": "surf_tx_drive", "xtx1": "surf_tx"},
                         tx_sha256=digest(HERE / "tx.lef"))
            priced = prepare()
            layout = resize_tx(priced, route, extracted=True)
            self.assertIn("n0 vdd surf_tx_drive", layout["deck"])
            self.assertIn("n1 vdd surf_tx", layout["deck"])
            self.assertIn("tx_layout.spice", layout["cell_files"])
            augmented = resize_tx(priced, route, extracted=True, augment=True)
            self.assertEqual(augmented["deck"].count("vdd surf_tx_drive"), 2)
            self.assertEqual(augmented["annotation"]["extra_tx"], ["xtx1"])
            self.assertEqual(augmented["annotation"]["routed_tx"], ["xtx0"])
            self.assertEqual(augmented["annotation"]["tx_drive_ff"], {"xtx0": 30, "xtx1": 30.01})
            priced["annotation"].pop("routed_tx")
            with self.assertRaises(ValueError):
                resize_tx(priced, route)
            graph["tx_drive"] = ["xtx1"]
            prepare()
            with self.assertRaises(ValueError):
                select(route)
            (route / "routed.spef").write_text("changed")
            with self.assertRaisesRegex(ValueError, "stale"):
                select(route)

    def test_routed_selection(self):
        row = json.loads((HERE / "tx_augmented.json").read_text())
        route = json.loads((HERE.parent / "wires/full_raised.json").read_text())
        for key, name in (("graph", "graph.json"), ("spef", "routed.spef"), ("rc", "rc.json")):
            self.assertEqual(row[key + "_sha256"], route["sha256"][name])
        self.assertEqual(row["routed_tx"], route["tx_drive"])
        self.assertEqual(route["tx_sha256"], digest(HERE / "tx.lef"))
        self.assertEqual(len(row["extra_tx"]), 13)
        self.assertEqual(set(row["tx_drive_ff"]), set(row["routed_tx"]+row["extra_tx"]))
        self.assertFalse(set(row["routed_tx"]) & set(row["extra_tx"]))
        self.assertTrue(all(row["tx_drive_ff"][k] > row["tx_limit_ff"] for k in row["extra_tx"]))

    def test_saved_cones(self):
        plan = json.loads((HERE / "tx_plan.json").read_text())
        route = json.loads((HERE.parent / "wires/spines.json").read_text())
        for key, name in (("graph", "graph.json"), ("spef", "routed.spef"), ("rc", "rc.json")):
            self.assertEqual(plan[key + "_sha256"], route["sha256"][name])
        self.assertEqual(len(plan["tx_drive_ff"]), 9)
        rows = json.loads((HERE / "tx_results.json").read_text())["cases"]
        control = rows["tx_control"]
        self.assertIn("t640", control["drivers"]["failing_pairs"])
        self.assertLess(control["and_rails"]["n640"][1], .5*control["supply_v"])
        prefix = rows["tx_prefix"]
        self.assertEqual(prefix["and_count"], 256)
        self.assertEqual(prefix["drivers"]["pairs"], 704)
        self.assertEqual(prefix["sinks"]["pairs"], 896)
        self.assertEqual(prefix["sinks"]["failing_pairs"], {})
        self.assertEqual(set(prefix["drivers"]["weak_v"]),
                         {"n640", "n644", "t644", "t648", "n652", "t652", "n653", "t653"})
        self.assertEqual(prefix["drivers"]["weakest"], "n652")
        self.assertEqual(prefix["min_overlap_ps"], prefix["and_rails"]["n652"][0])
        for pin, voltage in prefix["drivers"]["weak_v"].items():
            self.assertEqual(voltage, prefix["and_rails"][pin][1])
            self.assertGreater(voltage, .5*prefix["supply_v"])
            self.assertLess(voltage, .9*prefix["supply_v"])
        for key in ("active_cells", "load_cells", "source"):
            self.assertEqual(control[key], rows["tx_double"][key])
        for name in ("tx_double", "tx_extended", "tx_prefix"):
            row = rows[name]
            self.assertEqual(row["annotation"]["tx_drive_ff"], plan["tx_drive_ff"])
            model = "tx_layout.spice" if name == "tx_extended" else "tx.spice"
            self.assertEqual(row["annotation"]["tx_drive_sha256"], digest(HERE / model))
            for key in ("drivers", "sinks"):
                if name != "tx_prefix" or key != "drivers":
                    self.assertEqual(row[key]["failing_pairs"], {})
                    self.assertGreaterEqual(row[key]["min_peak_v"], .9*row["supply_v"])
                self.assertLess(row[key]["max_inactive_v"], .5*row["supply_v"])
                self.assertGreater(row[key]["min_gap_ps"], 0)
            self.assertGreater(row["min_overlap_ps"], 0)
            self.assertEqual(row["missing_overlap"], [])
            for level in row["levels"]:
                self.assertEqual(level["faults"], {})
                self.assertEqual(level["output_edges"], level["gates"]*2)


if __name__ == "__main__":
    unittest.main()
