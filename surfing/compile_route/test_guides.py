"""Exercise the compiler's guide pass without a router or saved build."""

from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.compile_route import guide_report, guides


def block():
    """Two complementary outputs and one pulse leaf share an indirect route."""
    cells = {
        "drive": ["example", dict(yt="high", yf="low", y="pulse")],
        "load": ["example", dict(b="low", a="high", fast="pulse")],
        "middle": ["example", dict(fast="pulse")],
        "near": ["example", dict(fast="pulse")],
    }
    nets = {}
    for name, (_, ports) in cells.items():
        for port, net in ports.items():
            nets.setdefault(net,{})[name+":"+port] = "output" if name == "drive" else "input"
    return dict(cells=cells, nets=nets, ports={}, branches={"f":["pulse","load:fast"]})


def seed(path):
    (path/"graph.json").write_text(json.dumps(block()))
    macro = "MACRO example\n  ORIGIN 0 0 ;\n  SIZE 1.000 BY 1.000 ;\n"
    for pin in ("a", "b", "fast", "y", "yt", "yf"):
        macro += f"  PIN {pin}\n    PORT\n      LAYER met2 ;\n      RECT 0.4 0.4 0.6 0.6 ;\n    END\n  END {pin}\n"
    (path/"cells.lef").write_text(macro+"END example\n")
    (path/"placed.def").write_text("""UNITS DISTANCE MICRONS 1000 ;
DIEAREA ( 0 0 ) ( 8650 6250 ) ;
 - drive example + FIXED ( 1000 1000 ) N ;
 - load example + PLACED ( 5000 1000 ) FN ;
 - middle example + PLACED ( 3000 1000 ) FS ;
 - near example + PLACED ( 2000 1000 ) N ;
""")
    rows = [" ".join(str(i*1000) for i in range(k)) for k in (8,6)]
    rows += [f"{x} {y} {z} 10 4" for x in range(8) for y in range(6) for z in range(2,6)]
    (path/"capacity.tsv").write_text("\n".join(rows)+"\n")
    detour = [(1000,1000,2000,5000,2), (1000,4000,6000,5000,3), (5000,1000,6000,5000,2)]
    direct = [(1000,1000,2000,2000,2), (1000,1000,6000,2000,3), (5000,1000,6000,2000,2)]
    taps = [(x,1000,x+1000,5000,2) for x in (2000,3000)]
    nets = {"high":detour, "low":direct, "pulse":detour+taps}
    (path/"route.guide").write_text(guides.grid.serialize(nets))
    return nets


class Policy(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.original = seed(self.root)
        script = "global_route\nreport_wire_length -global_route -summary\ndetailed_route\n"
        self.assertIn("source guides.tcl\ndetailed_route", guides.install(self.root, script))

    def test_uses_ports_and_topology(self):
        rows, peers = guides.classes(block())
        self.assertEqual(peers, {"high":"low", "low":"high"})
        self.assertEqual(rows["pulse"]["class"], "leaf")
        self.assertEqual(rows["high"]["class"], "data")
        self.assertEqual(len(rows["pulse"]["sinks"]), 3)
        graph = block()
        graph["cells"]["drive"][1] = dict(t0="high", f0="low")
        graph["nets"]["high"]["drive:t0"] = graph["nets"]["high"].pop("drive:yt")
        self.assertEqual(guides.classes(graph)[1], peers)

    def test_shortens_pair_and_multiterminal_leaf(self):
        result = guides.run(self.root)
        self.assertEqual(set(result["changed"]), {"high", "pulse"})
        for name, row in result["changed"].items():
            self.assertEqual(row["after"]["steps"], 4)
            self.assertLess(row["after"]["cap_ff"], row["before"]["cap_ff"])
            self.assertLessEqual(row["after"]["max_ohm"], row["before"]["max_ohm"])
        revised = guides.grid.parse((self.root/"repaired.guide").read_text())
        self.assertEqual(self.original["low"], revised["low"])
        self.assertTrue({(x,1,2) for x in (1,2,3,5)} <= guides.grid.expand(revised["pulse"],1000)[0])

    def test_refuses_unsupported_edits(self):
        old = dict(steps=7, cap_ff=8, max_ohm=9, vias=4)
        new = dict(old, steps=5, cap_ff=6)
        self.assertTrue(guides.acceptable(old,new,None,(0,1),(0,1)))
        self.assertFalse(guides.acceptable(old,new,dict(cap_ff=10),(0,1),(0,1)))
        self.assertFalse(guides.acceptable(old,dict(new,max_ohm=10),None,(0,1),(0,1)))
        self.assertFalse(guides.acceptable(old,new,None,(0,1),(1,1)))
        self.assertFalse(guides.acceptable(old,dict(new,vias=7),None,(0,1),(0,1)))

    def test_repeatable_import_in_foreign_workdir(self):
        result = guides.run(self.root)
        with TemporaryDirectory() as cwd:
            env = dict(os.environ, PYTHONHASHSEED="27", PYTHONPATH=str(Path(__file__).resolve().parents[2]))
            subprocess.run([sys.executable,"-B",self.root/"guides.py",self.root],
                           cwd=cwd, env=env, check=True, capture_output=True)
        self.assertEqual(json.loads((self.root/"repairs.json").read_text()), result)
        raw = (self.root/"repaired.guide").read_text()
        reversed_boxes = {k:v[::-1] for k,v in guides.grid.parse(raw).items()}
        saved = self.root/"imported.guide"
        saved.write_text(guides.grid.serialize(reversed_boxes))
        stats = guides.verify(self.root)
        self.assertEqual(stats, json.loads(json.dumps(stats)))
        saved.write_text((self.root/"route.guide").read_text())
        with self.assertRaisesRegex(ValueError, "changed"):
            guides.verify(self.root)

    def test_bounded_even_when_requested_by_many_nets(self):
        with patch.object(guides, "SEARCHES", 1):
            result = guides.run(self.root)
        self.assertEqual(result["examined"], ["pulse"])
        self.assertEqual(result["skipped"]["search_budget"], 2)

    def test_charge_a_shared_edge_once_per_accepted_net(self):
        key = self.root/"capacity.tsv"
        key.write_text(key.read_text().replace("10 4","10 10"))
        result = guides.run(self.root)
        saved = guides.grid.parse((self.root/"repaired.guide").read_text())
        self.assertFalse(result["changed"])
        for net, boxes in self.original.items():
            self.assertEqual(Counter(saved[net]), Counter(boxes))

    def test_missing_guide_fails_closed(self):
        del self.original["low"]
        (self.root/"route.guide").write_text(guides.grid.serialize(self.original))
        with self.assertRaisesRegex(ValueError, "inventory"):
            guides.run(self.root)

    def test_report_counts_loads_once_and_keeps_parallel_pins(self):
        rows, peers = guides.classes(block())
        rc = {name:dict(cap_ff=i, max_res_ohm=2*i)
              for name,i in (("high",8), ("low",6), ("pulse",20))}
        summary = guide_report.summary(rc, rows, peers)
        self.assertEqual(summary["imbalance_ff"]["n"], 1)
        self.assertEqual(summary["imbalance_ff"]["maximum"], 2)
        self.assertEqual(summary["families"]["leaf"]["cap_ff"]["n"], 1)
        self.assertEqual(summary["wire_end_total_ff"], 34)
        del rc["pulse"]
        with self.assertRaisesRegex(ValueError, "missing extracted"):
            guide_report.summary(rc, rows, peers)

    def test_selection_requires_an_improvement_without_regressions(self):
        control = dict(wire_um=10, wire_end_total_ff=8, imbalance_ff=None, families={})
        self.assertEqual(guide_report.screen(control, control)["preferred"], "control")
        trial = dict(control, wire_um=9)
        self.assertEqual(guide_report.screen(control, trial)["preferred"], "guided")
        trial["wire_end_total_ff"] = 8.5
        self.assertEqual(guide_report.screen(control, trial),
                         dict(preferred="control", improved=["wire_um"], worse=["wire_end_total_ff"]))

    def test_matched_extraction_evidence(self):
        folder = Path(__file__).parent/"evidence"/"guides"
        for name, nets, count in (("small_hd_wave",177,9), ("add8_wave",410,16)):
            for suffix in ("", "_place"):
                case = json.loads((folder/f"{name}{suffix}.json").read_text())
                self.assertEqual(case["nets"], nets)
                self.assertEqual(case["examined"], guides.SEARCHES)
                self.assertEqual(len(case["edited"]), count)
                self.assertEqual(case["policy_sha256"], guides.digest(Path(guides.__file__)))
                for key in ("graph.json", "placed.def", "route.guide", "cells.lef"):
                    self.assertEqual(len(case["common_sha256"][key]), 64)
                self.assertEqual(case["screen"], guide_report.screen(case["control"], case["guided"]))
                self.assertEqual(case["screen"]["preferred"], "control")
                self.assertIn("data.max_res_ohm", case["screen"]["improved"])
                self.assertGreater(case["changed_without_guide_edit"], 0)
                changed = sum(v["extracted"][0] != v["extracted"][1]
                              for v in case["edited"].values())
                self.assertEqual(sum(case["changed_rc_by_family"].values()),
                                 changed + case["changed_without_guide_edit"])
                for idx, side in enumerate(("control", "guided")):
                    self.assertEqual(case[side]["router_violations"], 0)
                    groups = case[side]["families"]
                    self.assertEqual(sum(row["cap_ff"]["n"] for row in groups.values()), nets)
                    for family, row in groups.items():
                        peak = case["peak_loads"][row["heaviest"]]
                        self.assertEqual(peak["family"], family)
                        self.assertEqual(peak["edited"], row["heaviest"] in case["edited"])
                        self.assertAlmostEqual(peak["extracted"][idx]["cap_ff"],
                                               row["cap_ff"]["maximum"], places=5)
                for change in case["edited"].values():
                    r = change["prediction"]
                    self.assertTrue(guides.acceptable(r["before"], r["after"], None,
                                                      r["pressure_before"], r["pressure_after"]))

    def test_unresolved_geometry_keeps_original_guide(self):
        source = self.root/"cells.lef"
        source.write_text(source.read_text().replace("LAYER met2", "LAYER met3"))
        result = guides.run(self.root)
        self.assertEqual(result["skipped"]["unresolved_access"], 3)
        self.assertEqual((self.root/"route.guide").read_bytes(), (self.root/"repaired.guide").read_bytes())

    def test_limited_capacity_after_other_commit(self):
        edge = (2,1,3)
        free = {edge:2}
        self.assertEqual(guides.crowding({edge}, free, set()), (0,1))
        free[edge] -= 1
        self.assertEqual(guides.crowding({edge}, free, set()), (1,1))
        self.assertEqual(guides.crowding({edge}, free, {edge}), (0,1))
