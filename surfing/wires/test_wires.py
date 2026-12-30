import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.wires.build import (
    SITE, WIDE, check_source, connectivity, driver_gains, read_macros, spine_positions,
    stretch, widen, write_inputs,
)
from surfing.wires.clearance import check
from surfing.wires.report import branches, digest, extract, resistance, distribution, group

DECK = """Pulse tree
Xp0_0_l0 clk p0_0_l0 vdd inv wn=2.4
Rp0_0_l0p0 p0_0_l0 f0 1.0
Cpadp0_0_l0 p0_0_l0 0 26.17398f
Xtx0 d0 f0 t0 n0 vdd surf_tx
Xrx0 t0 n0 clear q0 vdd surf_rx
.control
quit
.endc
"""

SPEF = """*SPEF "ieee 1481-1999"
*DESIGN_FLOW "PIN_CAP NONE"
*DELIMITER :
*C_UNIT 1 PF
*R_UNIT 1 OHM
*NAME_MAP
*1 t0
*2 xtx0
*3 xg1
*4 xg2
*D_NET *1 0.005
*CONN
*I *2:one O *D surf_tx
*I *3:at I *D sbuf
*I *4:bt I *D sand
*CAP
1 *2:one 0.003
2 *1:9 0.001
3 *1:9 *8:12 0.001
*RES
1 *2:one *1:9 1.5
2 *1:9 *3:at 2.5
3 *1:9 *4:bt 4
*END
"""
NETS = {"t0": {"xtx0:one": "output", "xg1:at": "input", "xg2:bt": "input"}}


class WiresTest(unittest.TestCase):
    def test_alias_and_padding(self):
        graph = connectivity(DECK)
        self.assertEqual(graph["branches"], {"f0": ["p0_0_l0", "xtx0:launch"]})
        self.assertEqual(graph["nets"]["p0_0_l0"],
                         {"xp0_0_l0:out": "output", "xtx0:launch": "input",
                          "cpadp0_0_l0:a": "input"})
        self.assertEqual(graph["cells"]["cpadp0_0_l0"][0], "pad7")
        self.assertEqual(graph["nets"]["t0"], {"xtx0:one": "output", "xrx0:one": "input"})
        with self.assertRaises(ValueError):
            connectivity(DECK.replace("d0 f0", "d0 clk"))
        with self.assertRaises(ValueError):
            connectivity(DECK.replace("t0 n0 clear", "missing n0 clear"))

    def test_units_drivers_and_path_resistance(self):
        rc, paths = extract(SPEF, NETS)
        self.assertEqual(rc["t0"], dict(cap_ff=5., ground_ff=4., coupling_ff=1., max_res_ohm=5.5))
        self.assertEqual(paths, {"xg1:at": 4., "xg2:bt": 5.5})
        alias = branches({"f1": ["t0", "xg1:at"], "f2": ["t0", "xg2:bt"]}, rc, paths)
        self.assertEqual(sum(r["cap_ff"] for r in alias.values()), 5.)
        self.assertEqual(alias["f2"]["max_res_ohm"], 5.5)

    def test_fail_closed_on_missing_or_inconsistent_spef(self):
        for old, new in [("1 PF", "1 FF"), ("*4:bt I", "*4:bf I"),
                         ("*4:bt I", "*4:bt O"), ("*2:one *1:9", "*2:one *1:8"),
                         ("0.005", "0.001"), ("2.5", "-1"), ("*D_NET", "*MISSING")]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                extract(SPEF.replace(old, new), NETS)
        self.assertEqual(resistance([("a","b",3),("a","c",1),("c","b",1)],"a",{"b"}), {"b":2})

    def test_layout_pins_and_grid(self):
        layout = Path(__file__).resolve().parents[1] / "layout"
        text = (layout / "cells.lef").read_text()
        widths = {}
        self.assertEqual(set(read_macros(text, widths, WIDE)), set(WIDE))
        self.assertEqual(widths, WIDE)
        with self.assertRaisesRegex(ValueError, "unexpected LEF pins"):
            read_macros(text.replace("PIN yt", "PIN yy"), {}, WIDE)
        support = (layout / "support.lef").read_text()
        names = ("inv", "tree_inv", "surf_tap", "surf_tx", "surf_rx")
        self.assertEqual(set(read_macros(support, widths, names)), set(names))
        with self.assertRaisesRegex(ValueError, "direction mismatch"):
            read_macros(support.replace("DIRECTION OUTPUT", "DIRECTION INPUT"), {}, names)

    def test_sized_inverters_use_real_support_footprints(self):
        graph = connectivity(DECK)
        graph["physical_kinds"] = {"xp0_0_l0": "inv_240"}
        support = Path(__file__).resolve().parents[1] / "layout/support.lef"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            size = path / "sized.lef"
            size.write_text(support.read_text().replace("tree_inv", "inv_240"))
            write_inputs(path, graph, .55, support=size, support_names=("inv_240",))
            self.assertIn("inv_240 xp0_0_l0", (path/"graph.v").read_text())
            self.assertEqual(graph["widths"]["inv_240"], 5)
            self.assertEqual(graph["counts"]["inv_240"], 1)
            with self.assertRaisesRegex(ValueError, "missing LEF macro"):
                write_inputs(path, graph, .55, support=support, support_names=("inv_240",))

    def test_driver_replication_preserves_nets_and_prices_physical_width(self):
        graph = connectivity(DECK)
        tree = "p0_0_l0"
        straps = Path(__file__).resolve().parents[1] / "layout" / "boost.lef"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            write_inputs(path, graph, .55)
            base_area = graph["cell_area_um2"]
            base_floorplan = (path / "floorplan.tcl").read_bytes()
            base_nets = json.dumps(graph["nets"])
            widen(graph, {tree: 3})
            write_inputs(path, graph, .55, straps=straps)
            self.assertEqual(graph["cells"]["x" + tree][0], "tree_inv")
            self.assertEqual(graph["physical_kinds"]["x" + tree], "tree_inv_3x")
            self.assertIn("tree_inv_3x xp0_0_l0", (path / "graph.v").read_text())
            self.assertEqual(json.dumps(graph["nets"]), base_nets)
            self.assertEqual((path / "floorplan.tcl").read_bytes(), base_floorplan)
            delta = graph["widths"]["tree_inv_3x"] - graph["widths"]["tree_inv"]
            self.assertGreater(delta, 0)
            self.assertAlmostEqual(graph["cell_area_um2"] - base_area, delta * SITE)
            with self.assertRaisesRegex(ValueError, "fresh"):
                widen(graph, {tree: 2})

    def test_driver_replication_rejects_bad_gains_and_data_nets(self):
        for net, gain in [("p0_0_l0", 1), ("p0_0_l0", 4), ("p0_0_l0", 2.0),
                          ("t0", 2), ("clk", 2), ("f0", 2), ("missing", 2)]:
            with self.subTest(net=net, gain=gain), self.assertRaises(ValueError):
                widen(connectivity(DECK), {net: gain})
        graph = connectivity(DECK)
        widen(graph, {"p0_0_l0": 2}, ["xtx0"])
        self.assertEqual(graph["physical_kinds"]["xtx0"], "surf_tx_drive")
        self.assertEqual(graph["cells"]["xtx0"][0], "surf_tx")
        with self.assertRaisesRegex(ValueError, "single-pair"):
            widen(connectivity(DECK), {"p0_0_l0": 2}, ["xrx0"])

    def test_fixed_power_clearance_for_mirrored_rows(self):
        lef = """MACRO example
  SIZE 2.3 BY 5.44 ;
  PIN at
    PORT
      LAYER met2 ;
      RECT 0.55 0.300 0.83 0.68 ;
    END
  END at
END example"""
        placement = """UNITS DISTANCE MICRONS 1000 ;
COMPONENTS 1 ;
    - gate example + PLACED ( 1000 5440 ) FS ;
      NEW met2 370 + SHAPE DRCFILL ( 1840 10880 ) ( 3380 10880 )"""
        result = check(lef, placement)
        self.assertEqual(result["violations_nm"], {"gate:PIN at": 115.434})
        self.assertFalse(check(lef, placement.replace(" FS ;", " N ;"))["violations_nm"])
        self.assertFalse(check(lef.replace("0.300", "0.325"), placement)["violations_nm"])
        with self.assertRaisesRegex(ValueError, "PDN"):
            check(lef, placement.replace("370", "350"))

    def test_routing_requires_a_matching_seed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            hashes = {}
            for name in ("placed.def", "graph.json", "cells.lef", "floorplan.tcl"):
                (root / name).write_text(name)
                hashes[name] = digest(root / name)
            manifest = dict(routed=False, sha256=hashes)
            (root / "placement.json").write_text(json.dumps(manifest))
            self.assertEqual(check_source(root), manifest)
            with self.assertRaises(FileNotFoundError):
                check_source(root, require_route=True)
            (root / "placed.def").write_text("stale")
            with self.assertRaisesRegex(ValueError, "changed source placed.def"):
                check_source(root)

    def test_driver_report_binds_the_sizing_to_the_route(self):
        hashes = {"graph.json": "logic", "routed.spef": "wires"}
        gains = {"b0_2": 3}
        report = json.dumps({"sha256": hashes, "route_stats": {"boost": {"gains": gains}}})
        self.assertEqual(driver_gains(report, hashes), gains)
        self.assertEqual(driver_gains(json.dumps(gains), hashes), gains)
        for key in hashes:
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "different"):
                driver_gains(report, {**hashes, key: "different"})
        changed = json.loads(report)
        changed["route_stats"]["stretch_tx"] = {"inverters": 8}
        with self.assertRaisesRegex(ValueError, "modified pulse chain"):
            driver_gains(json.dumps(changed), hashes)

    def test_pulse_extension_adds_two_separate_loaded_wires(self):
        text = ("Example\nXb0_neg1 clk b0_neg1 vdd inv wn=0.8\n"
                "Xb0_0 clk b0_neg1 b0_0 vdd surf_tap wn=2.4\n"
                "Xb0_1 clk b0_neg1 b0_1 vdd surf_tap wn=2.4\n")
        g = connectivity(stretch(text, ["xb0_0"]))
        self.assertEqual(g["cells"]["xb0_0"][1]["b"], "xb0_0_end")
        self.assertEqual(g["cells"]["xb0_1"][1]["b"], "b0_neg1")
        self.assertEqual(g["cells"]["xdelay1_xb0_0"][1]["in"], "b0_neg1")
        for n in ["xb0_0_mid", "xb0_0_end"]:
            self.assertEqual(group(n), "stretch")
            self.assertCountEqual(g["nets"][n].values(), ["input", "output"])
        for bad in [["xb0_0", "xb0_0"], ["xb0_neg1"], ["xb4_2"]]:
            with self.assertRaises(ValueError):
                stretch(text, bad)

    def test_physical_data_masters_preserve_logical_pins(self):
        deck = DECK.replace(".control", "Xg1 t0 n0 clk t1 n1 vdd sbuf\n.control")
        graph = connectivity(deck)
        widen(graph, {"p0_0_l0": 2}, ["xtx0"], {"xg1": 3})
        self.assertEqual(graph["physical_kinds"]["xg1"], "sbuf_x3")
        self.assertEqual(graph["cells"]["xg1"][0], "sbuf")
        self.assertEqual(graph["nets"], connectivity(deck)["nets"])
        with self.assertRaisesRegex(ValueError, "invalid data drive"):
            widen(connectivity(deck), {}, data_drive={"xg1": 5})

    def test_alternate_graphs_match_physical_ports_and_taps(self):
        from surfing.tile.run import design
        import optimized
        layout = Path(__file__).resolve().parents[1] / "layout"
        for name, variant, pairs, gates in [("tile", "fanout", 4, 1524),
                                            ("tile", "fused", 4, 1028),
                                            ("dot4", "fanout", 2, 381)]:
            with self.subTest(name=name, variant=variant), tempfile.TemporaryDirectory() as tmp:
                arith = optimized.build(name, variant)
                deck = design(name, graph_obj=arith, by_output=True, wn=.95)["deck"]
                graph = connectivity(deck)
                write_inputs(Path(tmp), graph, .55, layout / "tracks.lef", layout / "support.lef")
                self.assertEqual(len(arith["nodes"]), gates)
                inputs = len(arith["inputs"])
                self.assertEqual(graph["counts"][f"surf_tx{pairs}"], inputs // pairs)
                for n in range(inputs):
                    for rail, pin in [("t", "t"), ("n", "f")]:
                        net = graph["nets"][f"{rail}{n}"]
                        self.assertEqual(net[f"xtx{n//pairs}:{pin}{n%pairs}"], "output")
                        self.assertEqual(list(net.values()).count("input"), 2)
                if name == "tile":
                    taps = arith["depth"] + 1
                    self.assertEqual(spine_positions(graph).count("setPlacementStatus FIRM"),
                                     4 * (taps + 2 * (taps + 2)))

    def test_same_graph_and_area_for_free_and_fixed_chains(self):
        root = Path(__file__).resolve().parent
        free, fixed = [json.loads((root / f"{name}.json").read_text())
                       for name in ("grouped", "spines")]
        for key in ("graph.v", "cells.lef", "logic.lib", "floorplan.tcl"):
            self.assertEqual(free["sha256"][key], fixed["sha256"][key])
        for item in (free, fixed):
            self.assertEqual(sum(item["counts"].values()), item["physical_cells"])
            area = sum(item["widths"][k]*n*SITE for k, n in item["counts"].items())
            self.assertAlmostEqual(item["cell_area_um2"], area)
            totals = {key: stat["cap_ff"]["n"] for key, stat in item["statistics"].items()}
            self.assertEqual(totals["data"], 4000)
            self.assertEqual(sum(totals.values()), item["routed_nets"])
            self.assertEqual(item["routed_nets"], 5002)
        self.assertIn("spines.tcl", fixed["sha256"])
        self.assertNotIn("spines.tcl", free["sha256"])

    def test_local_routes_have_the_same_core_and_fanout_as_their_seeds(self):
        folder = Path(__file__).resolve().parent
        for name, seed in [("local", "grouped"), ("local_spines", "spines")]:
            route = json.loads((folder / f"{name}.json").read_text())
            original = json.loads((folder / f"{seed}.json").read_text())
            self.assertTrue(route["routed"])
            self.assertEqual(route["router_violations"], 0)
            self.assertEqual(route["source_placement_sha256"], original["sha256"]["placed.def"])
            for key in ("cell_area_um2", "placed_core_area_um2", "sink_pins", "tree_branches",
                        "routed_nets", "physical_cells", "counts"):
                self.assertEqual(route[key], original[key])

    def test_drawn_tile_matches_selected_masters_and_fanout(self):
        folder = Path(__file__).resolve().parent
        seed = json.loads((folder / "local_spines.json").read_text())
        route = json.loads((folder / "full_raised.json").read_text())
        self.assertTrue(route["routed"])
        self.assertEqual(route["router_violations"], 0)
        self.assertEqual(route["refit_from_sha256"], seed["sha256"]["placed.def"])
        self.assertEqual(route["deck_sha256"], seed["deck_sha256"])
        for key in ("routed_nets", "sink_pins", "tree_branches", "placed_core_area_um2"):
            self.assertEqual(route[key], seed[key])
        for role, source in {"layout": "layout/raised.lef", "support": "layout/support.lef",
                             "straps": "layout/boost.lef", "tx": "drive/tx.lef",
                             "sizing": "wires/local_spines_gains.json"}.items():
            self.assertEqual(route[role + "_sha256"], digest(folder.parent / source))
        self.assertEqual(route["boost"], json.loads((folder / "local_spines_gains.json").read_text()))
        counts = route["counts"]
        self.assertEqual(len(route["tx_drive"]), counts["surf_tx_drive"])
        self.assertEqual(len(route["boost"]), counts["tree_inv_2x"] + counts["surf_tap_2x"])
        area = sum(route["widths"][name] * n * SITE for name, n in counts.items())
        self.assertAlmostEqual(area, route["cell_area_um2"])

    def test_four_output_tile_inventory(self):
        folder = Path(__file__).resolve().parent
        route = json.loads((folder / "fanout.json").read_text())
        self.assertEqual(route["topology"], "fanout")
        self.assertTrue(route["routed"] and route["shorten"] and route["pair_taps"])
        self.assertEqual(route["router_violations"], 0)
        for role, filename in (("layout", "raised"), ("support", "support"),
                               ("alternate", "alternate")):
            self.assertEqual(route[role + "_sha256"],
                             digest(folder.parent / "layout" / (filename + ".lef")))
        counts = route["counts"]
        self.assertEqual(counts["surf_tx4"], 64)
        self.assertEqual(counts["surf_tap"], 60)
        self.assertEqual(route["statistics"]["data"]["cap_ff"]["n"],
                         2 * (4 * counts["surf_tx4"] + sum(counts[k] for k in WIDE)))
        self.assertEqual(sum(v["cap_ff"]["n"] for v in route["statistics"].values()),
                         route["routed_nets"])

    def test_empirical_p95(self):
        self.assertEqual(distribution(range(1,101))["p95"], 95)
