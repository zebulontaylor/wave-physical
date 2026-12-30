"""Unit tests for coordinate changes, route detours and single-count wire loads."""

from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compile_rc import Scorer, estimate_net, groups, net_cost, pair_cost
from surfing.compile_rc import predict, predict_layout, score
from surfing.compile_rc.compare import digest, errors, hit_rate
from surfing.compile_rc.model import MODEL, _tree
from surfing.grouping.group import Placement
from surfing.pre_rc.estimate import geometry

HERE = Path(__file__).resolve().parent


def tiny():
    l = Placement.__new__(Placement)
    l.lef = {"surf_tx":(2000, 3000, {"one":(1000, 1000), "zero":(1000, 2000)}),
             "sbuf":(3000, 3000, {"at":(1000, 1000), "af":(1000, 2000)})}
    l.instances = {"xtx0":(0,0,"N"), "xg1":(14000,0,"N")}
    l.ports = {}
    l.graph = dict(nets={"t0":{"xtx0:one":"output", "xg1:at":"input"},
                         "n0":{"xtx0:zero":"output", "xg1:af":"input"},
                         "unused":{"xg1:yt":"output"}},
                   cells={"xtx0":["surf_tx",{}], "xg1":["sbuf",{}]},
                   branches={"f0":["pulse","xtx0:launch"]})
    return l


class Cost(unittest.TestCase):
    def test_tx_and_unused(self):
        layout = tiny()
        row = estimate_net(layout, "n0")
        self.assertEqual(row["class"], "transmitter")
        self.assertEqual(row["length_um"], 14.)
        self.assertEqual(row["cap_ff"], 14*MODEL["cap_ff"][0])
        self.assertAlmostEqual(row["sink_r"]["xg1:af"],
                               14*MODEL["resistance_ohm"][0]+2*MODEL["resistance_ohm"][2])
        self.assertIsNone(estimate_net(layout, "unused"))
        self.assertEqual(net_cost(None), 0.)
        self.assertEqual(groups(layout), {"pairs":{"t0":"n0"}, "timing":{"pulse":["t0"]}})

    def test_accept_incremental_move(self):
        layout = tiny()
        cache = Scorer(layout)
        before = score(layout)
        self.assertEqual(cache.cost("t0")+cache.cost("n0"), before["cost"])
        layout.instances["xg1"] = (21000, 3500, "S")
        rows = cache.rows()
        local = sum(net_cost(r) for r in rows.values())+pair_cost(rows["t0"],rows["n0"])
        self.assertAlmostEqual(local, score(layout)["cost"])
        self.assertGreater(local,before["cost"])
        self.assertEqual(rows["n0"],estimate_net(layout,"n0"))
        self.assertGreater(pair_cost(rows["t0"],rows["n0"]), 0.)

    def test_deterministic_order_and_shared_corridor(self):
        layout = tiny()
        copy = deepcopy(layout)
        copy.graph["nets"] = dict(reversed(copy.graph["nets"].items()))
        a,b = predict_layout(layout),predict_layout(copy)
        self.assertEqual(a,b)
        self.assertEqual(a["summary"],score(layout))
        self.assertEqual(a["summary"]["nets"],2)
        self.assertEqual(a["summary"]["sinks"],2)
        self.assertEqual(a["sink_rc_ps"].keys(), a["sink_r"].keys())
        for row in a["rc"].values():
            self.assertAlmostEqual(row["cap_ff"], row["ground_ff"]+row["coupling_ff"])
            self.assertGreater(row["parallel_demand"], 0.)
            self.assertGreater(row["wire_rc_ps"], 0.)
            self.assertEqual(a["sink_rc_ps"][row["worst_sink"]], row["wire_rc_ps"])

    def test_tree_matches_reference(self):
        for points in ([(0,0), (500,800), (500,1500), (0,1500)],
                       [(400,550), (0,0), (550,300), (800,300), (550,300)]):
            dx,dy,paths = _tree(points)
            self.assertEqual(((dx/1000,dy/1000), [(x/1000,y/1000) for x,y in paths]),
                             geometry(points))

    def test_duplicate_sink(self):
        layout = tiny()
        layout.graph["nets"]["n0"] = {"xtx0:zero":"output", "xg1:at":"input"}
        with self.assertRaisesRegex(ValueError,"duplicate sink"):
            predict_layout(layout)


class Guide(unittest.TestCase):
    def test_detour(self):
        layout = tiny()
        p = 6900
        boxes = {"t0":[(0,0,3*p,p,3)],
                 "n0":[(0,0,p,3*p,2), (2*p,0,3*p,3*p,2), (0,2*p,3*p,3*p,3)]}
        a = predict_layout(layout, boxes)
        row = a["rc"]["n0"]
        self.assertAlmostEqual(row["detour_um"], 4*p/1000)
        self.assertAlmostEqual(row["hpwl_um"], 14.)
        self.assertGreater(row["cap_ff"],a["rc"]["t0"]["cap_ff"])
        self.assertGreater(a["sink_r"]["xg1:af"],a["sink_r"]["xg1:at"])
        self.assertEqual(a["limits"]["detour_um"][0]["net"],"n0")
        self.assertIn("pair_tail", row["flags"])
        self.assertEqual(a["rc"]["t0"]["parallel_demand"],0.)

    def test_missing_net(self):
        with self.assertRaisesRegex(ValueError,"inventory"):
            predict_layout(tiny(), {"t0":[]})

    def test_predictor_does_not_read_extraction(self):
        with TemporaryDirectory() as path, patch("surfing.compile_rc.report.read_layout", return_value=tiny()):
            for name in ("rc.json","sink_r.json","routed.def","routed.spef","route.guide"):
                (Path(path)/name).write_bytes(b"\xff")
            self.assertEqual(predict(path),predict_layout(tiny()))

    def test_metrics_include_tails(self):
        actual = {"a":1., "b":4.}
        report = errors({"a":2., "b":1.}, actual)
        self.assertEqual((report["mae"],report["bias"],report["p95"]), (2.,-1.,3.))
        self.assertEqual(report["worst"]["pin"],"b")
        with self.assertRaisesRegex(ValueError,"inventories"):
            errors({"b":4.}, actual)
        rows = {"a":{"coupling_ff":1.,"cap_ff":6.},"b":{"coupling_ff":2.,"cap_ff":4.}}
        self.assertEqual(hit_rate(rows,rows,"coupling_ff",1),dict(count=1,overlap=1,by_wire_cap=0))


class Examples(unittest.TestCase):
    def test_identical_preflight_coverage(self):
        results = json.loads((HERE/"placed.json").read_text())["designs"]
        self.assertEqual(len(results),9)
        for i,row in enumerate(results[:8]):
            key = "opt" if i%2 else "base"
            manifest = HERE.parent/"compile_route/evidence"/key/(row["design"]+".json")
            original = json.loads(manifest.read_text())
            self.assertEqual(row["sha256"]["preflight.json"],digest(manifest))
            self.assertEqual(row["placement"]["sinks"],original["sink_pins"])
            self.assertEqual(row["placement"]["nets"],sum(original["nets"].values()))
        self.assertEqual(results[-1]["design"], "add32_wave")

    def test_reference_routes(self):
        self.check_routes("reference.json", 4)
        self.check_routes("compiled.json", 8)

    def check_routes(self, filename, count):
        archive = json.loads((HERE/filename).read_text())
        self.assertEqual(len(archive["designs"]), count)
        for name, fingerprint in archive["coefficients"].items():
            file = HERE/name if name=="sharing.json" else HERE.parent/"pre_rc"/name
            self.assertEqual(digest(file),fingerprint)
        for row in archive["designs"]:
            for key in ("placement","guide"):
                result = row[key+"_error"]
                self.assertEqual(result["cap_ff"]["count"],row[key]["nets"])
                self.assertEqual(result["sink_r_ohm"]["count"],row[key]["sinks"])
                self.assertLess(result["cap_ff"]["mae"],result["nominal_ff"]["mae"])
                self.assertGreater(result["coupling_tail"]["overlap"], 10)
