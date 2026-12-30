"""Offline checks for extracted HD geometry, timing samples and capture histories."""

from collections import defaultdict
import csv
from decimal import Decimal
import json
from pathlib import Path
import re
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from pvt.cellrc import extract, four, stage, sweep
from pvt.cellrc.extract import HERE, hd


class Cells(unittest.TestCase):
    def test_device_comparison(self):
        source = "X0 VGND A Y VNB nfet w=650000u l=150000u"
        layout = "X2 Y A VGND VNB nfet l=0.15 w=0.65 ad=0.17"
        self.assertEqual(extract.devices(source), extract.devices(layout))
        for altered in (layout.replace("VNB", "VPB"), layout.replace("A", "B"),
                        layout.replace("0.65", "0.66"), layout + "\n" + layout):
            self.assertNotEqual(extract.devices(source), extract.devices(altered))

    def test_cell_views(self):
        metadata = json.loads((HERE/"stages.json").read_text())
        self.assertEqual(metadata["views_sha256"], {name: hd.digest(HERE/name) for name in extract.VIEWS})
        geometry = json.loads(extract.GEOMETRY.read_text())["cells"]
        selected = set()
        for name, cells in extract.VIEWS.items():
            text = (HERE/name).read_text()
            parts = re.findall(r"^\.subckt (\w+) ([^\n]*)\n(.*?)^\.ends$", text, re.M | re.S)
            self.assertEqual([part[0] for part in parts], list(cells))
            for cell, pins, body in parts:
                self.assertNotIn(cell, selected)
                selected.add(cell)
                widths = defaultdict(list)
                caps = defaultdict(Decimal)
                nodes = set()
                for row in body.splitlines():
                    if row.startswith("M"):
                        _, d, g, s, b, model, *params = row.split()
                        nodes.update((d, g, s, b))
                        kind = model.removeprefix(hd.PR)
                        self.assertIn(kind, ("nfet_01v8__model", "pfet_01v8_hvt__model"))
                        args = {k: Decimal(v) for k, v in (p.split("=") for p in params)}
                        self.assertTrue(all(args[k] > 0 for k in ("ad", "as", "pd", "ps", "l", "w")))
                        widths[kind[0]].append(args["w"]*1000)
                    else:
                        label, a, b, value = row.split()
                        self.assertRegex(label, "^C[0-9]+$")
                        self.assertNotEqual(a, b)
                        self.assertRegex(value, "^[0-9.]+f$")
                        self.assertGreater(Decimal(value[:-1]), 0)
                        caps[a] += Decimal(value[:-1])
                        caps[b] += Decimal(value[:-1])
                self.assertTrue(set(pins.split()) <= nodes)
                self.assertTrue(caps and set(caps) <= nodes)
                if cell in extract.EXTRA:
                    self.assertEqual([len(widths[k]) for k in "np"],
                                     [4, 4] if cell == "dlygate4sd1_1" else [6, 6])
                else:
                    for k in "np":
                        self.assertEqual(len(widths[k]), geometry[cell][k]["fingers"])
                        self.assertEqual(sum(widths[k]), geometry[cell][k]["width_nm"])
                if cell == "dlygate4sd3_1":
                    self.assertEqual([caps[node] for node in ("a_49_47#", "a_285_47#", "a_391_47#")],
                                     list(map(Decimal, ("1.06773", "1.17738", "0.91981"))))
        self.assertEqual(len(selected), 22)

    def test_stage_grid(self):
        meta = json.loads((HERE/"stages.json").read_text())
        for field, value in stage.inputs().items():
            self.assertEqual(meta[field], value)
        self.assertEqual(meta["results_sha256"], hd.digest(HERE/"stages.csv"))
        libs = json.loads(stage.fetch.MANIFEST.read_text())["corners"]
        for name in stage.CORNERS:
            self.assertEqual(meta["corners"][name]["lib_sha256"], libs[name]["sha256"])
        with (HERE/"stages.csv").open() as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual([(r["corner"], r["cell"], r["output"], int(r["index"])) for r in rows],
                         [(name, cell, edge, index) for name in stage.CORNERS for cell in stage.CELLS
                          for edge in ("rise", "fall") for index in stage.INDICES])
        for row in rows:
            self.assertTrue(all(float(row[key]) > 0 for key in row if key.endswith(("_ps", "_ff"))))
            if row["cell"] == "dlygate4sd3_1":
                self.assertLess(float(row["junctions_delay_ps"]), float(row["schematic_delay_ps"]))
                self.assertLess(float(row["schematic_delay_ps"]), float(row["lib_delay_ps"]))
                self.assertLess(float(row["lib_delay_ps"]), float(row["extracted_delay_ps"]))

    def test_history(self):
        early = {"counts": [1, 1, 1, 1], "clk_code": 1}
        late = {"counts": [1, 1, 1, 2], "clk_code": 2}
        events = [[{"reads": str(i % 2)*(k-1) + str(1-i % 2)*(11-k)}
                   for k in late["counts"]] for i in range(4)]
        self.assertEqual(four.decode(events, [early, late]), late)
        self.assertEqual(four.classify(events, [early, late]), "match")
        self.assertEqual(four.classify(events, [early]), "no row")
        self.assertIsNone(four.decode(events, [late, late]))
        events[-1][3]["reads"] = "0"*10
        self.assertEqual(four.classify(events, [early, late]), "disagree")
        self.assertIsNone(four.decode(events, [early, late]))
        events[-1][3]["reads"] = "1"+"0"*8+"X"
        self.assertEqual(four.classify(events, [early, late]), "unknown")
        self.assertIsNone(four.decode(events, [early, late]))

    def test_two_taps(self):
        archive = json.loads((HERE/"events.json").read_text())
        for key, value in sweep.monitor.inputs().items():
            self.assertEqual(archive[key], value)
        self.assertEqual(archive["view_sha256"], hd.digest(HERE/"monitor.spice"))
        rows = archive["records"]
        self.assertEqual([(r["process"], r["temp_c"], r["mv"], r["step_ps"]) for r in rows], sweep.POINTS)
        models = {}
        for r in rows:
            self.assertEqual(models.setdefault(r["process"], r["models_sha256"]), r["models_sha256"])
            for digest in (r["trace_sha256"], r["deck_sha256"], *r["models_sha256"].values()):
                self.assertRegex(digest, "^[0-9a-f]{64}$")
        for step, name in ((40, "results.csv"), (20, "refine.csv")):
            selected = [r for r in rows if r["step_ps"] == step]
            self.assertEqual((HERE/name).read_text(), sweep.monitor.csv_text(selected))
        cases = {point: sweep.monitor.summarize(r["events"])
                 for point, r in zip(sweep.POINTS, rows, strict=True)}
        for step in (20, 40):
            self.assertEqual(cases["tt", 25, 1800, step]["clk_code"], 2)
            self.assertEqual(cases["ss", -40, 1400, step]["decision"], "unsettled")
        for mv, k in ((1600, 3), (1760, 2)):
            point = cases["ss", -40, mv, 40]
            self.assertEqual(point["clk_code"], 2)
            self.assertEqual((point["far_rise_k"], point["far_fall_k"]), (k, k))

        self.assertEqual(cases["ff", -40, 1950, 40]["clk_code"], 1)

    def test_four_taps(self):
        archive = json.loads((HERE/"four.json").read_text())
        for key, value in four.inputs(HERE.parent/"monitor/bounds.json").items():
            self.assertEqual(archive[key], value)
        libs = json.loads(stage.fetch.MANIFEST.read_text())["corners"]
        self.assertLess(set(four.ORDER), {n for n, v in libs.items() if v["in_range"]})
        self.assertFalse(four.EXTRA.keys() & libs.keys())
        rows = archive["records"]
        plan = four.CASES + four.INTERMEDIATE + four.REFINE
        self.assertEqual([(r["corner"], r["step_ps"], r["pairs"]) for r in rows], plan)
        by_point = dict(zip(plan, rows, strict=True))
        for name, cases in (("four", four.CASES), ("intermediate", four.INTERMEDIATE),
                            ("four_refine", four.REFINE)):
            self.assertEqual((HERE/f"{name}.csv").read_text(), four.csv_text([by_point[p] for p in cases]))
        models = {}
        for r in rows:
            key = r["corner"][:2]
            self.assertEqual(models.setdefault(key, r["model_sha256"]), r["model_sha256"])
            for digest in (r["trace_sha256"], r["deck_sha256"], *r["model_sha256"].values()):
                self.assertRegex(digest, "^[0-9a-f]{64}$")
            row = four.summarize(r)
            for design in four.DESIGNS:
                self.assertEqual(bool(row[design+"_code"]), row["history"] == "match")
                if r["corner"] in four.EXTRA:
                    self.assertNotIn(row[design+"_grid"], ("inside", "outside"))

        for step in (20, 40):
            for name, indices in (("ss_n40C_1v40", "4556"), ("ss_n40C_1v52", "3334")):
                row = four.summarize(by_point[name, step, 1])
                self.assertEqual(row["capture_indices"], f"{indices} {indices}")
                self.assertEqual(row["history"], "no row")
        point = by_point["ff_n40C_1v85", 40, 1]
        self.assertEqual(four.summarize(point)["history"], "disagree")
        for i, event in enumerate(point["events"]):
            self.assertLess(event[-1]["delay_ps"], four.PERIOD)
            self.assertEqual(event[-1]["k"], i+1)

        for design, path in four.SHORT.tables.items():
            entries = json.loads(path.read_text())["entries"]
            self.assertEqual(len(entries), 9)
            for case in four.INTERMEDIATE:
                self.assertIsNone(four.decode(by_point[case]["events"], entries))
            actual = four.summarize(by_point["tt_025C_1v80", 40, 1])
            self.assertEqual(actual[design+"_code"], 3)
            self.assertEqual(actual[design+"_grid"], "inside")

            conflict = four.summarize(by_point["ss_n40C_1v44", 40, 1])
            self.assertEqual(conflict["sta_counts"], "3345")
            self.assertEqual(conflict["capture_indices"], "3445 3445")
            self.assertGreater(conflict["d_guard_ps"], 900)
            self.assertEqual(conflict[design+"_code"], 9)
            self.assertEqual(conflict[design+"_grid"], "outside")


if __name__ == "__main__":
    unittest.main()
