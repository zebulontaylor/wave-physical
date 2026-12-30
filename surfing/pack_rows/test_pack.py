"""Check the grid, timing anchors, pulse assignments and pre-route area ladder."""

from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.compact_route.route import BUILD
from surfing.grouping.group import Placement
from surfing.grouping.place import Rows
from surfing.pack_rows.place import boundary, compact, crop_tile, floorplan, DX, DY
from surfing.pack_rows.preview import compare
from surfing.pack_rows.route import prepare
from surfing.pack_rows.swap import exchange
from surfing.padfree.route import template
from surfing.pre_rc.estimate import DEFAULT
from surfing.wires.report import digest


def tiny():
    """Two timing anchors and four gates on opposing edges of six rows."""
    layout = Placement.__new__(Placement)
    layout.rows = floorplan(34000)
    layout.ports = {}
    layout.instances = {}
    layout.lef = {"cell": (4*DX, DY, {"a": (690, 1020)})}
    layout.fixed = {"tap", "inv"}
    for name, x, y, orient in (("tap", 32, 2, "N"), ("inv", 36, 3, "S"),
                                ("a", 0, 0, "FN"), ("b", 4, 1, "FS"),
                                ("c", 65, 4, "N"), ("d", 69, 5, "S")):
        layout.instances[name] = (10120+x*DX, 10880+y*DY, orient)
    layout.graph = dict(core_um=34, cells={k: ["cell", {}] for k in layout.instances})
    return layout


class Packing(unittest.TestCase):
    def test_whole_rows_and_sites(self):
        rows = floorplan(134000)
        self.assertEqual(len(rows), 24)
        self.assertEqual(rows[0], ("10120", "10880", "N", "291", "460"))
        self.assertEqual(rows[-1], ("10120", "136000", "FS", "291", "460"))
        self.assertEqual(len(floorplan(131439)), 23)
        self.assertEqual(len(floorplan(131440)), 24)
        with self.assertRaises(ValueError):
            floorplan(0)

    def test_translate_and_refit(self):
        source = tiny()
        layout = deepcopy(source)
        compact(layout, 12500)
        self.assertEqual(layout.graph["cells"], source.graph["cells"])
        self.assertEqual(layout.fixed, source.fixed)
        for k in layout.fixed:
            x, y, orient = source.instances[k]
            self.assertEqual(layout.instances[k], (x-23*DX, y-2*DY, orient))
        for k, (_, _, orient) in source.instances.items():
            self.assertEqual(orient in ("FN", "S"), layout.instances[k][2] in ("FN", "S"))
        for row in Rows(layout).row.values():
            self.assertTrue(all(b[0]-a[1] != DX for a, b in zip(row, row[1:])))
        with self.assertRaises(ValueError):
            compact(tiny(), 7000)

    def test_boundary_tracks(self):
        ports = dict(a=("met2", 86640, 0, 86780, 485),
                     b=("met3", 176960, 121230, 177760, 121530))
        out = boundary(ports, 177760, 154000)
        self.assertEqual(out["a"][2::2], (0, 485))
        self.assertEqual(out["b"][1::2], (153200, 154000))
        self.assertEqual((out["a"][1]+70) % DX, 230)
        self.assertEqual((out["b"][2]+150) % 680, 340)
        for bad in (dict(c=ports["b"]), dict(c=("met2", 86645, 0, 86785, 485)),
                    dict(c=("met2", 160, 0, 300, 485))):
            with self.assertRaises(ValueError):
                boundary(ports | bad, 177760, 154000)

    def test_crop_mirrored_tile(self):
        tile = tiny()
        tile.graph["topology"] = "local_tx2"
        cx = 10120 + 36*DX
        for lo, hi, site in (("tap", "inv", 5), ("a", "b", 13), ("c", "d", 32)):
            tile.instances[lo] = 10120+site*DX, 10880, "N"
            tile.instances[hi] = 10120+(68-site)*DX, 10880+3*DY, "FS"
        tile.ports = dict(clk=("met3", cx-400, 22630, cx+400, 22930),
                          d0=("met2", cx+160, 53515, cx+300, 54000),
                          clear=("met3", 53200, 22630, 54000, 22930))
        bad = deepcopy(tile)
        bad.ports["clk"] = ("met3", cx+60, 22630, cx+860, 22930)
        with self.assertRaisesRegex(ValueError, "mirror axis"):
            crop_tile(bad)
        source = deepcopy(tile)
        crop_tile(tile)
        self.assertEqual(tile.rows, floorplan(28640))
        for k, (x, y, orient) in source.instances.items():
            self.assertEqual(tile.instances[k], (x-5*DX, y, orient))
        self.assertEqual(tile.pin("clk"), (cx-5*DX, 22780))
        self.assertEqual(tile.ports["d0"][-1], 48640)
        self.assertEqual(tile.ports["clear"][3], 48640)

    def test_ladder(self):
        preview = json.loads((HERE / "preview.json").read_text())
        baseline = json.loads((HERE.parent / "padfree/dot4_padfree.json").read_text())
        self.assertEqual(preview["model_sha256"], digest(DEFAULT))
        self.assertEqual(preview["source_sha256"], baseline["seed_sha256"])
        self.assertEqual(preview["padfree"]["placement_sha256"], baseline["sha256"]["placement.tcl"])
        for trial in preview["trials"]:
            rows = floorplan(trial["core_edge_nm"])
            self.assertEqual(len(rows), trial["rows"])
            self.assertEqual(trial["sites_per_row"], int(rows[0][3]))
            self.assertEqual(trial["occupied_um2"], baseline["cell_area_um2"])
            self.assertEqual(trial["estimated_pair_delta_ff"]["n"], 306)
            self.assertEqual(trial["hpwl_um"]["tx"]["n"], 128)
            self.assertEqual(trial["hpwl_um"]["data"]["n"], 484)
            self.assertLess(trial["row_area_um2"], baseline["placed_core_area_um2"])

    def test_routed_dot(self):
        source = json.loads((HERE.parent / "padfree/dot4_padfree.json").read_text())
        packed = json.loads((HERE / "dot4_pack134.json").read_text())
        trials = json.loads((HERE / "preview.json").read_text())["trials"]
        point, = (t for t in trials if t["core_edge_nm"] == 134000)
        self.assertTrue(packed["routed"] and packed["compacted"] and packed["padfree"])
        self.assertEqual(packed["router_violations"], 0)
        self.assertEqual(packed["clearance"]["violations_nm"], {})
        self.assertEqual(packed["clearance"]["instances"], 387)
        self.assertEqual(packed["routed_nets"], 754)
        self.assertEqual(packed["sink_pins"], 1529)
        for key in ("counts", "widths", "occupied_um2", "physical_cells", "cell_area_um2",
                    "nets", "sink_pins", "routing_reserve", "openroad"):
            self.assertEqual(packed[key], source[key])
        for name in ("source.spice", "cells.lef", "logic.lib", "graph.v", "route.tcl"):
            self.assertEqual(packed["sha256"][name], source["sha256"][name])
        self.assertEqual(packed["seed_hpwl_um"], source["placed_hpwl_um"])
        self.assertEqual(packed["sha256"]["placement.tcl"], point["placement_sha256"])
        self.assertEqual(packed["placed_core_area_um2"], point["row_area_um2"])
        self.assertEqual(packed["die_um"], [154, 154])
        self.assertEqual(packed["utilization"], point["utilization"])
        self.assertEqual(packed["rail_loads"]["pair_delta_ff"]["n"], 306)

    def test_burst_and_reset_counterexample(self):
        control = json.loads((HERE.parent / "padfree/evidence/routed_tt640.json").read_text())
        fail = json.loads((HERE / "evidence/tt640.json").read_text())
        for key in ("source", "corner", "supply_v", "temperature_c", "coverage",
                    "data_offset_ps", "step_ps", "ramp_ps", "includes_sha256"):
            self.assertEqual(fail[key], control[key])
        self.assertEqual(fail["verdict"], "fail")
        self.assertEqual(fail["errors"], {"data_overlap": 1, "sink_overlap": 2})
        self.assertEqual(fail["quality"]["gates"]["max_reset"]["pin"], "n139")
        self.assertGreater(fail["data_extrema"]["highest_trough"]["v"], .1*fail["supply_v"])
        self.assertIn(1920, fail["guarded_read_ps"])
        for trial in fail["fixed_trials"]:
            self.assertEqual(trial["bad_bits"], 0)
            self.assertEqual([int(t["high"], 16) for t in trial["reads"]], [0, 900, 123, 552, 471, 471])

    def test_reroute_keeps_floorplan(self):
        base = json.loads((HERE / "dot4_pack134.json").read_text())
        guided = json.loads((HERE / "dot4_pack134_guide.json").read_text())
        comparison = json.loads((HERE / "repair_comparison.json").read_text())
        for key in ("placed.def", "cells.lef", "graph.json", "source.spice", "floorplan.tcl"):
            self.assertEqual(base["sha256"][key], guided["sha256"][key])
        for label, data in (("original", base), ("revised", guided)):
            report = comparison[label]
            for k in ("placed.def", "routed.def", "routed.spef", "openroad.log"):
                self.assertEqual(report["sha256"][k], data["sha256"][k])
            self.assertEqual(report["drc"]["counts"][-1], 0)
        self.assertEqual(guided["repaired_guides"], ["t176", "t179", "t255"])
        self.assertIn("kept", comparison["guides"]["candidates"]["n139"])

    def test_exchange_one_shared_track(self):
        # n1 takes a long detour around a busy column. n2 can move one
        # column east if the same two horizontal end tracks are free.
        positions = dict(a=(30, 10), b=(30, 60), c=(32, 13), d=(32, 64))
        layout = SimpleNamespace(pin=positions.get, graph={"nets": {"n1": "ab", "n2": "cd"}})
        nets = dict(n1=[(0, 10, 40, 20, 3), (0, 60, 40, 70, 3), (0, 10, 10, 70, 2),
                        (30, 10, 40, 20, 2), (30, 60, 40, 70, 2)],
                    n2=[(30, 10, 40, 70, 2)])
        free = {(x, y, z): 0 for x in range(7) for y in range(8) for z in range(2, 6)}
        with self.assertRaisesRegex(ValueError, "no two-rail repair"):
            exchange(layout, nets, 10, free, "n1")
        for y in range(1, 6):
            free[4, y, 2] = 1
        free[3, 1, 3] = free[3, 6, 3] = 1
        updated, changes = exchange(layout, nets, 10, free, "n1")
        self.assertEqual(updated["n1"], nets["n2"])
        self.assertEqual(changes["n1"]["repaired_steps"], 5)
        self.assertEqual(changes["n2"]["repaired_steps"], 7)

    def test_failed_exchange_stays_separate(self):
        failed = json.loads((HERE / "swap_diagnostic.json").read_text())
        plan = json.loads((HERE / "swap_exchange.json").read_text())
        base = json.loads((HERE / "dot4_pack134.json").read_text())
        self.assertEqual(failed["sha256"]["placed.def"], base["sha256"]["placed.def"])
        self.assertEqual(plan["sha256"]["placed.def"], base["sha256"]["placed.def"])
        self.assertEqual(set(plan["changes"]), {"n139", "n145"})
        saved = sum(c["original_steps"] - c["repaired_steps"] for c in plan["changes"].values())
        self.assertEqual(saved, plan["tracks"]["released_tracks"] - plan["tracks"]["added_tracks"])
        self.assertFalse(failed["routed"])
        self.assertTrue(failed["interrupted"])
        self.assertEqual([failed["drc_by_iteration"][str(i)] for i in range(14, 22)], [3]*8)
        self.assertEqual(len(failed["residual"]), 3)
        for marker in failed["residual"]:
            self.assertEqual(marker["kind"], "Short")
            self.assertEqual(set(marker["sources"]), {"net:p0_3_l0", "net:t188"})

    def test_coupled_launches(self):
        control = json.loads((HERE.parent / "padfree/evidence/routed_tt640.json").read_text())
        for path in sorted((HERE / "evidence").glob("*.json")):
            result = json.loads(path.read_text())
            ann = result["annotation"]
            with self.subTest(name=path.stem):
                route = json.loads((HERE / (ann["route"]+".json")).read_text())
                self.assertEqual(ann["graph_sha256"], route["sha256"]["graph.json"])
                self.assertEqual(ann["spef_sha256"], route["sha256"]["routed.spef"])
                self.assertTrue(ann["coupled"])
                self.assertEqual(result["coverage"], control["coverage"])
                self.assertEqual(result["source"]["words"], control["source"]["words"])
                self.assertEqual(result["verdict"] == "pass", not result["errors"])
                if result["errors"]:
                    continue
                self.assertEqual(len(result["handoffs"]), 5)
                self.assertGreater(min(r["tx_lead_ps"] for r in result["handoffs"]), 0)
                self.assertGreater(min(result["old_arithmetic_during_tx"]), 0)
                center = result["fixed_read_ps"]
                self.assertIn(center, result["guarded_read_ps"])
                self.assertEqual([r["delay_ps"] for r in result["fixed_trials"]],
                                 [center-20, center, center+20])
                for trial in result["fixed_trials"]:
                    self.assertEqual([int(r["high"], 16) for r in trial["reads"]],
                                     [0, 900, 123, 552, 471, 471])
                    self.assertTrue(all(r["unknown"] == "0x0" for r in trial["reads"]))
                for measured in result["quality"].values():
                    self.assertEqual(measured["incomplete_groups"], 0)
                    self.assertEqual(measured["observed_rises"], 6*measured["groups"])
                    self.assertLess(measured["max_reset"]["volts"], .1*result["supply_v"])
                    self.assertGreaterEqual(measured["min_peak"]["volts"], .9*result["supply_v"])

    @unittest.skipUnless((BUILD / "dot4_tight/results.json").exists(), "requires dot4_tight")
    def test_rebuild_ladder_and_active_cells(self):
        source = BUILD / "dot4_tight"
        stored = json.loads((HERE / "preview.json").read_text())
        edges = [row["core_edge_nm"] for row in stored["trials"]]
        self.assertEqual(compare(source, edges), stored)
        layout, _ = template(source)
        original = deepcopy(layout)
        compact(layout, 134000)
        self.assertEqual(len(layout.fixed), 40)
        self.assertEqual(len(layout.instances), 387)
        self.assertEqual(len(layout.ports), 44)
        for key in ("cells", "physical_kinds", "nets", "ports", "branches", "ladder"):
            self.assertEqual(layout.graph[key], original.graph[key])
        for k in layout.fixed:
            x, y, orient = original.instances[k]
            self.assertEqual(layout.instances[k], (x-25*DX, y-2*DY, orient))

    @unittest.skipUnless((BUILD / "dot4_tight/results.json").exists(), "requires dot4_tight")
    def test_inputs_match_the_padfree_control(self):
        from surfing.compact_rc.deck import design
        baseline = json.loads((HERE.parent / "padfree/dot4_padfree.json").read_text())
        with TemporaryDirectory() as root:
            trial = Path(root) / "packed"
            prepare(trial, BUILD / "dot4_tight", 134000)
            same = ("graph.v", "source.spice", "cells.lef", "logic.lib", "layout.lef",
                    "alternate.lef", "support.lef")
            for file in same:
                self.assertEqual(digest(trial / file), baseline["sha256"][file])
            for file in ("floorplan.tcl", "placement.tcl"):
                self.assertNotEqual(digest(trial / file), baseline["sha256"][file])
            for corner in ("tt", "ff", "ss"):
                d, graph = design(trial, corner)
                self.assertNotIn("Cpad", d["deck"])
                self.assertTrue(graph["compacted"] and graph["padfree"])
                self.assertEqual(len(d["generated"]["masters"]), 387)

    @unittest.skipUnless((BUILD / "dot4_pack134/results.json").exists(), "requires extracted dot")
    def test_crop_extracted_copies(self):
        from surfing.compact_route.repeat import template as repeat
        tile, deck = repeat(BUILD / "dot4_pack134")
        self.assertNotIn("Cpad", deck)
        self.assertEqual(len(tile.ports), 106)
        self.assertEqual(len(tile.instances), 1548)
        self.assertEqual(sum(len(v)-1 for v in tile.graph["nets"].values()), 6116)
        self.assertEqual(tile.rows, floorplan(266920))
        self.assertEqual(tile.graph["core_um"], 266.92)
        self.assertEqual(tile.pin("clk"), (143520, 142460))
        for line in Rows(tile).row.values():
            self.assertTrue(all(b[0]-a[1] != DX for a, b in zip(line, line[1:])))


if __name__ == "__main__":
    unittest.main()
