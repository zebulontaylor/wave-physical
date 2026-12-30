"""Offline checks for access geometry, library binding and placement replay."""

from collections import defaultdict
import json
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest

from surfing.exit_access.check import spacing
from surfing.exit_access.survey import digest, lanes, marker_bins, report, tracks, violations
from surfing.exit_access.tracks import blocked, options, PHASES
from surfing.exit_access.view import draw
from surfing.grouping.group import _geometry

HERE = Path(__file__).resolve().parent
EVIDENCE = HERE/"evidence"
ROUTES = HERE.parent/"compile_route/evidence/routes"
FIRST = "dot4_tx2_lead2"
NEXT = "dot4_tx2_spread"


def record(path):
    return json.loads(path.read_text())


def unpack(archive,name,out):
    """Read only known files under the selected top from the replay archives."""
    target = out/name
    target.mkdir()
    required = ["placed.def","inputs.json","graph.json","cells.lef","source.spice"]
    if name==FIRST:
        required.extend(["drc.rpt-49.rpt","preflight.json","placement.tcl"])
    with tarfile.open(archive/(name+".tar.xz"),"r:xz") as tar:
        for item in required:
            (target/item).write_bytes(tar.extractfile(name+"/"+item).read())
    return target


class Access(unittest.TestCase):
    def test_access_pitch(self):
        self.assertEqual(spacing({"a":(690,1020),"b":(2070,1020),"c":(690,1700)}),
                         dict(same_row_gap_nm=640,inter_row_clearance_nm=350,min_rail_pitch_nm=1020))
        for b in ((690,1020),(1610,1020),(690,1530)):
            with self.assertRaises(ValueError):
                spacing({"a":(690,1020),"b":b})

    def test_neighbours_and_stripes(self):
        nodes = {"a":(103730,1700,"a"),"b":(105110,1700,"b"),"c":(106490,1700,"c")}
        self.assertEqual(options(nodes,[],163000)["b"],2)
        self.assertEqual(options(nodes,[105110],163000)["b"],0)
        nodes["c"] = (106490,1700,"b")
        self.assertEqual(options(nodes,[105110],163000)["b"],1)
        nodes["a"] = (103730,2380,"a")
        self.assertEqual(options(nodes,[105110],163000)["b"],2)

    def test_clear_channels(self):
        self.assertEqual((tracks(14,"met2"),tracks(15,"met2")),(15,15))
        self.assertEqual(tracks(14,"met4")+tracks(15,"met4"),15)
        grid = defaultdict(set)
        lanes(grid,"met4",(104310,10640,105910,152560))
        self.assertEqual(grid[15,9,"met4"],{104420,105340,106260})
        with self.assertRaises(ValueError):
            list(violations("violation type: Short"))

    def test_staggered_library(self):
        old = record(HERE.parent/"cell_shrink/folded.json")
        new = record(HERE/"stagger.json")
        self.assertEqual(PHASES,118)
        self.assertEqual(new["phases"],PHASES)
        self.assertEqual(new["abutment"]["items"],0)
        self.assertEqual(new["abutment"]["instances"],20)
        self.assertEqual(new["schematic_sha256"],old["schematic_sha256"])
        self.assertEqual(new["cells"].keys(),old["cells"].keys())
        for suffix in ("spice","lef"):
            name = "stagger."+suffix
            self.assertEqual(digest(HERE/name),new["sha256"][name])
        self.assertEqual(new["sha256"]["folded.json"],digest(HERE.parent/"cell_shrink/folded.json"))
        macros = _geometry((HERE/"stagger.lef").read_text())
        for name,item in new["cells"].items():
            original = old["cells"][name]
            for key in ("ports","directions","width_um","height_um","drawn_fets","logical_fets"):
                self.assertEqual(item[key],original[key])
            self.assertTrue(item["mos_graph_match"] and item["gds_roundtrip_match"])
            self.assertEqual((item["access_drc_errors"],item["drc_errors"]),(0,0))
            old_pins,new_pins = original["pin_centres_nm"],item["pin_centres_nm"]
            self.assertEqual(macros[name][2],{k:tuple(xy) for k,xy in new_pins.items()})
            moves = {k:[xy,new_pins[k]] for k,xy in old_pins.items() if xy!=new_pins[k]}
            self.assertEqual(item["access_phases"],dict(before=blocked(old_pins),after=blocked(new_pins),moves=moves))
            if name=="sxor3":
                self.assertEqual((blocked(old_pins),blocked(new_pins)),(28,3))
                self.assertEqual(set(moves),{"ct","cf"})
            else:
                self.assertFalse(moves)
                self.assertEqual(item["tcl_sha256"],original["tcl_sha256"])
            for (x,y),(u,v) in moves.values():
                self.assertEqual((u,abs(v-y)),(x,680))

    def test_preflight_replay(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            first = unpack(EVIDENCE,FIRST,root)
            retry = unpack(ROUTES,NEXT,root)
            original = record(HERE.parent/f"compile_route/evidence/executions/{FIRST}.json")[FIRST]["attempts"][0]
            for file in ("graph.json","placement.tcl","preflight.json"):
                self.assertEqual(original["sha256"][file],digest(first/file))
            analysis = report([first,retry],first/"drc.rpt-49.rpt",HERE/"stagger.lef")
            self.assertEqual(analysis,record(EVIDENCE/"survey.json"))
            self.assertEqual(draw(retry),(EVIDENCE/"exit.svg").read_text())
            self.assertEqual(len(analysis["reference_markers"]),10)
            self.assertEqual(marker_bins(analysis["reference_markers"]),
                             {(15,7):2,(15,9):4,(15,10):3,(15,11):1})
            for name,before,after in ((FIRST,19,2),(NEXT,16,0)):
                trial = analysis["trials"][name]
                self.assertEqual((trial["baseline"]["blocked"],trial["stagger"]["blocked"]),(before,after))
                self.assertEqual(trial["baseline"]["estimated"]["peak_ff"],trial["stagger"]["estimated"]["peak_ff"])
                for case in (trial["baseline"],trial["stagger"]):
                    self.assertEqual(case["blocked"]+case["one_way"]+case["two_way"],2244)
            self.assertEqual(analysis["trials"][NEXT]["sha256"]["placed.def"],
                             record(ROUTES/(NEXT+".json"))["sha256"]["placed.def"])
            changed = retry/"cells.lef"
            changed.write_text(changed.read_text()+"\n")
            with self.assertRaisesRegex(ValueError,"Changed placement input cells.lef"):
                report([retry],None,HERE/"stagger.lef")

    def check_fixture(self,tag):
        q = record(EVIDENCE/(tag+"_access.json"))
        p = record(EVIDENCE/(tag+".json"))
        self.assertEqual(q["sha256"][tag+".json"],digest(EVIDENCE/(tag+".json")))
        self.assertTrue(p["sha256"].items()<=q["sha256"].items())
        self.assertEqual(q["signal_exits"]+q["boundary_pins"],p["conductors"]["isolated_signal_terminals"])
        self.assertEqual((q["placements"],q["signal_exits"],q["isolated_conductors"]),(387,2244,2290))
        self.assertEqual((q["magic_errors"],q["klayout_items"]),(0,0))
        self.assertGreater(q["klayout_categories"],0)
        self.assertEqual(q["same_row_gap_nm"],640)
        self.assertEqual(q["inter_row_clearance_nm"],350)
        return q

    def test_placed_control(self):
        q = self.check_fixture(FIRST)
        survey = record(EVIDENCE/"survey.json")["trials"][FIRST]
        self.assertTrue(survey["sha256"].items()<=q["sha256"].items())

    def test_placed_variant(self):
        q = self.check_fixture("dot4_stagger")
        projection = record(EVIDENCE/"dot4_stagger_projection.json")
        original = record(ROUTES/(NEXT+".json"))
        self.assertEqual(projection["scope"],"placement_only")
        self.assertTrue(projection["original"].items()<=original["sha256"].items())
        self.assertTrue(projection["projected"].items()<=q["sha256"].items())
        for name in ("placed.def","source.spice"):
            self.assertEqual(projection["original"][name],projection["projected"][name])
        self.assertEqual(q["sha256"]["stagger.json"],digest(HERE/"stagger.json"))


if __name__=="__main__":
    unittest.main()
