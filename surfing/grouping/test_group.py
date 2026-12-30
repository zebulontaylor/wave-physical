"""Offline placement and circuit checks for the pulse regrouping pass."""

from collections import Counter
from itertools import combinations_with_replacement, product
import json
from pathlib import Path
import tempfile
import unittest

from surfing.grouping.compare import apply, categories, compare, metrics
from surfing.grouping.group import Placement, _geometry, assignment, hpwl, placement_tcl, regroup
from surfing.grouping.place import (Rows, _boxes, _cost, _pack, _shorten_data, _weight,
                                    clear_gaps, optimize, widen_tcl)
from surfing.tree.tree import distribute
from surfing.wires.build import ROOT, connectivity, proxy, stretch, write_inputs
from surfing.wires.report import digest


def fixture(path, pairs=False, long_data=False):
    """Two five-transmitter taps with one deliberately distant load apiece."""
    text, locations = [], {}
    for k in range(2):
        pins = [f"f{5*k+i}" for i in range(5)]
        prefix = f"p{k}_0_"
        root, sites = "clk", [30, 200, 135, 165]
        if pairs:
            root = f"b{k}_0"
            text.append(f"X{root} clk clk {root} vdd surf_tap")
            locations[f"x{root}"] = (20, k)
            locations[f"x{prefix}b1"] = (225, k)
            sites.extend((252, 276, 300, 324))
        text.append(distribute(root, prefix, pins, capacity=8*len(sites), tx=True)[0])
        for i, site in enumerate((212, 44, 60, 76, 92)):
            j = 5*k+i
            text.append(f"Xtx{j} d{j} f{j} t{j} n{j} vdd surf_tx")
            locations[f"xtx{j}"] = (site, k)
        locations[f"x{prefix}b0"] = (110, k)
        for i, site in enumerate(sites):
            locations[f"x{prefix}l{i}"] = (site, k)
            if i:
                locations[f"cpad{prefix}l{i}"] = (site-10, k)
    if long_data:
        text.append("Xrx0 t0 n0 clear q0 vdd surf_rx")
        locations["xrx0"] = (2, 1)
        locations["xtx0"] = (338, 0)
    deck = "\n".join(text) + "\n"
    graph = connectivity(deck)
    write_inputs(path, graph, .55)
    lines = ["UNITS DISTANCE MICRONS 1000 ;",
             "ROW r0 unithddbl 0 0 N DO 360 BY 1 STEP 460 0 ;",
             "ROW r1 unithddbl 0 5440 FS DO 360 BY 1 STEP 460 0 ;"]
    for name, (kind, _) in graph["cells"].items():
        site, row = locations[name]
        fixed = name.startswith("xb") if pairs else name.endswith("_b0")
        status = "FIXED" if fixed else "PLACED"
        orient = "FS" if row else "N"
        lines.append(f" - {name} {kind} + {status} ( {460*site} {5440*row} ) {orient} ;")
    for j, pin in enumerate(graph["ports"]):
        lines.append(f" - {pin} + NET {pin} + DIRECTION INPUT + USE SIGNAL\n"
                     "   + PORT + LAYER met2 ( -55 -100 ) ( 55 100 )\n"
                     f"   + PLACED ( {j*1000+55} 100 ) N ;")
    (path/"placed.def").write_text("\n".join(lines))
    return deck


class TestGrouping(unittest.TestCase):
    def setUp(self):
        scratch = ROOT/"build/surfing/grouping"
        scratch.mkdir(parents=True, exist_ok=True)
        folder = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.deck = fixture(self.path)

    def test_saved_extraction_matches_wire_reports(self):
        here = Path(__file__).resolve().parent
        for name in ("free", "paired", "fanout"):
            report = json.loads((here/f"{name}.json").read_text())
            for key, side in (("source", "before"), ("trial", "after")):
                if name == "fanout" and side == "before":
                    self.assertNotIn("cap_ff", report[side])
                    continue
                route = json.loads((here.parent/"wires"/(report[key]+".json")).read_text())
                self.assertEqual(report["area_um2"], route["cell_area_um2"])
                if side == "after":
                    self.assertEqual(report["before"]["sha256"]["placed.def"],
                                     route["source_placement_sha256"])
                for filename, digest in report[side]["sha256"].items():
                    self.assertEqual(digest, route["sha256"][filename])
                caps = report[side]["cap_ff"]
                for label in ("branch", "data", "tap", "spine"):
                    for field, value in route["statistics"][label]["cap_ff"].items():
                        self.assertEqual(caps[label][field], value)
                total = sum(caps[k]["total"] for k in ("level_0", "level_1", "level_2", "later_data"))
                self.assertAlmostEqual(total, caps["data"]["total"], places=4)
                leaf = route["statistics"]["leaf"]["cap_ff"]
                self.assertEqual(leaf["n"], caps["leaf"]["n"]+caps["pad_only"]["n"])
                self.assertAlmostEqual((caps["leaf"]["total"]+caps["pad_only"]["total"])/leaf["n"],
                                       leaf["mean"], places=5)

    def test_equivalent_sinks_and_rc_pairs(self):
        grouped = regroup(self.deck, self.path)
        self.assertIn("Rp0_0_l1p0 p0_0_l1 f0 ", grouped)
        self.assertIn("Cwirep0_0_l1p0b f0 0 ", grouped)
        self.assertIn("Rp1_0_l1p0 p1_0_l1 f5 ", grouped)
        self.assertEqual(grouped, regroup(self.deck, self.path))
        before, after = map(connectivity, (self.deck, grouped))
        self.assertEqual(before["ports"], after["ports"])
        self.assertEqual(Counter(src for src, _ in before["branches"].values()),
                         Counter(src for src, _ in after["branches"].values()))
        for wire, pair in before["branches"].items():
            src, pin = after["branches"][wire]
            self.assertEqual(pair[1], pin)
            self.assertEqual(src.rsplit("_", 1)[0], pair[0].rsplit("_", 1)[0])
        for net, pins in before["nets"].items():
            if "_l" not in net:
                self.assertEqual(pins, after["nets"][net])

        def unchanged(text):
            return [s for s in text.splitlines() if not s.startswith(("R", "Cwire"))]

        self.assertEqual(unchanged(self.deck), unchanged(grouped))

    def test_physical_graph_matches_spice(self):
        for localize in (False, True):
            layout = Placement(self.path)
            if localize:
                optimize(layout)
            apply(layout, assignment(layout))
            netlist = connectivity(regroup(self.deck, self.path, localize=localize))
            for key in ("cells", "branches", "nets", "ports"):
                self.assertEqual(netlist[key], layout.graph[key])
        report = compare(self.path)
        self.assertEqual(report["changed_leaf"], 4)
        self.assertLess(report["after"]["hpwl_um"]["leaf"]["total"],
                        report["before"]["hpwl_um"]["leaf"]["total"])
        self.assertNotIn("cap_ff", report["after"])

    def test_reject_crossing_taps(self):
        layout = Placement(self.path)
        mapping = assignment(layout)
        mapping["f0"], mapping["f5"] = mapping["f5"], mapping["f0"]
        with self.assertRaisesRegex(ValueError, "changed spine or level"):
            apply(layout, mapping)

    def test_reject_mixed_pin_capacitances(self):
        layout = Placement(self.path)
        layout.graph["branches"]["f1"][1] = "xgate:fast"
        with self.assertRaisesRegex(ValueError, "incompatible loads"):
            assignment(layout)

    def test_placement_seed_without_extraction(self):
        layout = Placement(self.path)
        (self.path/"openroad.log").write_text("PLACEMENT checked=1\n")
        files = ("placed.def", "cells.lef", "graph.json", "openroad.log")
        hashes = {f: digest(self.path/f) for f in files}
        report = {"routed": False, "sha256": hashes}
        (self.path/"placement.json").write_text(json.dumps(report))
        data = metrics(layout, self.path)
        self.assertEqual(data["sha256"], hashes)
        self.assertNotIn("cap_ff", data)
        (self.path/"placed.def").write_text("")
        with self.assertRaisesRegex(ValueError, "changed file"):
            metrics(layout, self.path)

    def test_shared_transmitter_uses_one_leaf_for_four_pairs(self):
        graph = connectivity(
            "Xtx0 d0 p0_0_l0 t0 n0 t1 n1 t2 n2 t3 n3 vdd surf_tx4\n"
            "Xp0_0_l0 clk p0_0_l0 vdd inv\n"
            "Xp0_1_l0 clk p0_1_l0 vdd inv\n"
            "Xg4 t0 n0 t1 n1 p0_1_l0 t4 n4 vdd sand\n"
            "Xg5 t2 n2 t3 n3 p0_1_l0 t5 n5 vdd sand\n"
            "Xrx0 t4 n4 clear q0 vdd surf_rx\n")
        groups = categories(graph)
        self.assertEqual(set(groups["level_0"]), {f"{r}{i}" for r in "tn" for i in range(4)})
        self.assertEqual(set(groups["level_1"]), {"t4", "n4"})

    def test_check_mismatched_sources(self):
        with self.assertRaisesRegex(ValueError, "different connectivity"):
            regroup(self.deck.replace("d0 f0", "d10 f0"), self.path)
        with self.assertRaisesRegex(ValueError, "incomplete tree wire"):
            regroup(self.deck.replace("p0b f0 ", "p0b f4 "), self.path)

    def test_localize_legal_and_reproducible(self):
        placement = Placement(self.path)
        old = placement.instances.copy()
        optimize(placement)
        Rows(placement)
        self.assertNotEqual(old, placement.instances)
        self.assertEqual(len(placement.fixed), 2)
        for key in placement.fixed:
            self.assertEqual(placement.instances[key], old[key])
        self.assertEqual(placement.tcl(), placement_tcl(self.path, localize=True))
        self.assertIn("xp1_0_b0 50600 5440 MX FIRM", placement.tcl())
        self.assertIn("clk met2 0 0 110 200", placement.tcl())

    def test_pairs_hold_backbone_and_place_neighbors(self):
        deck = fixture(self.path, pairs=True)
        layout = Placement(self.path)
        old = layout.instances.copy()
        optimize(layout, pair_taps=True)
        Rows(layout)
        for k in range(2):
            tap = f"xb{k}_0"
            self.assertEqual(old[tap], layout.instances[tap])
            a, b = [layout.instances[f"xp{k}_0_b{j}"] for j in range(2)]
            self.assertEqual(a[1:], b[1:])
            self.assertEqual(abs(a[0]-b[0]), layout.lef["tree_inv"][0])
        apply(layout, assignment(layout))
        revised = regroup(deck, self.path, localize=True, pair_taps=True)
        self.assertEqual(layout.graph["nets"], connectivity(revised)["nets"])
        with self.assertRaisesRegex(ValueError, "requires local placement"):
            placement_tcl(self.path, pair_taps=True)

    def test_target_long_data_rails(self):
        deck = fixture(self.path, long_data=True)
        layout = Placement(self.path)
        receiver = layout.instances["xrx0"]
        before = metrics(layout)["hpwl_um"]["data"]["maximum"]
        _shorten_data(layout)
        after = metrics(layout)["hpwl_um"]["data"]["maximum"]
        self.assertLess(after, before)
        self.assertEqual(layout.instances["xrx0"], receiver)
        Rows(layout)
        with self.assertRaisesRegex(ValueError, "requires local placement"):
            placement_tcl(self.path, shorten=True)
        layout = Placement(self.path)
        optimize(layout, shorten=True)
        apply(layout, assignment(layout))
        revised = regroup(deck, self.path, localize=True, shorten=True)
        self.assertEqual(connectivity(revised)["nets"], layout.graph["nets"])

    def test_reject_overlap(self):
        placement = Placement(self.path)
        placement.instances["xtx1"] = placement.instances["xtx2"]
        with self.assertRaisesRegex(ValueError, "illegal placement"):
            Rows(placement)

    def test_single_site_gaps(self):
        layout = Placement(self.path)
        layout.instances["xp0_0_l0"] = (460, 0, "N")
        layout.instances["xtx4"] = (97*460, 0, "N")
        layout.instances["xtx0"] = (347*460, 0, "N")
        fixed = {k: layout.instances[k] for k in layout.fixed}
        clear_gaps(layout)
        for intervals in Rows(layout).row.values():
            for a, b in zip(intervals, intervals[1:]):
                self.assertNotEqual(b[0]-a[1], 460)
        self.assertEqual(fixed, {k: layout.instances[k] for k in layout.fixed})
        old = layout.instances.copy()
        clear_gaps(layout)
        self.assertEqual(layout.instances, old)

    def test_impossible_gap_between_fixed_cells(self):
        layout = Placement(self.path)
        layout.fixed.add("xtx4")
        layout.instances["xtx4"] = (97*460, 0, "N")
        with self.assertRaisesRegex(ValueError, "cannot remove one-site gaps"):
            clear_gaps(layout)

    def test_resize_matches_exhaustive_small_row(self):
        for widths in product((1, 2), repeat=3):
            starts = [0, widths[0], sum(widths[:2])]
            for fixed in product((False, True), repeat=3):
                row = list(zip((0, 1, 4), (1, 2, 1), widths, fixed, strict=True))

                def cost(sites):
                    shifts = [(2*(left-site)+old-new)**2
                              for site, (left, old, new, _) in zip(sites, row, strict=True)]
                    return sum(s for s, firm in zip(shifts, fixed) if firm), sum(shifts)

                gaps = combinations_with_replacement(range(7-sum(widths)), 3)
                best = min(cost([x+d for x, d in zip(starts, offsets)]) for offsets in gaps)
                self.assertEqual(cost(_pack(6, row)), best)
        with self.assertRaisesRegex(ValueError, "widened row needs"):
            _pack(1, [(0, 1, 2, True)])

    def test_wider_fixed_master(self):
        layout = Placement(self.path)
        target = self.path/"wider"
        target.mkdir()
        graph = layout.graph
        graph["physical_kinds"] = {k: v[0] for k, v in graph["cells"].items()}
        graph["physical_kinds"]["xp0_0_b0"] = "tree_inv_3x"
        (target/"graph.json").write_text(json.dumps(graph))
        addition = proxy("tree_inv_3x", ["in", "out"], 18)
        lef = (self.path/"cells.lef").read_text()
        (target/"cells.lef").write_text(lef.replace("END LIBRARY", addition+"\nEND LIBRARY"))
        script = widen_tcl(self.path, target)
        self.assertIn("xp0_0_b0 47840 0 R0 FIRM", script)
        self.assertIn("xp1_0_b0 50600 5440 MX FIRM", script)
        self.assertEqual(script.split("foreach {name layer")[1],
                         layout.tcl().split("foreach {name layer")[1])

    def test_stretch_on_mirrored_anchors(self):
        deck = ("Xb0_0 clk clk b0_0 vdd surf_tap\n"
                "Xb1_0 clk clk b1_0 vdd surf_tap\n"
                "Xg0 clk clk clk t0 n0 vdd sbuf\n")
        write_inputs(self.path, connectivity(deck), .55)
        (self.path/"placed.def").write_text("""UNITS DISTANCE MICRONS 1000 ;
ROW r0 unithddbl 0 0 N DO 90 BY 1 STEP 460 0 ;
ROW r1 unithddbl 0 5440 FS DO 90 BY 1 STEP 460 0 ;
 - xb0_0 surf_tap + FIXED ( 4600 0 ) N ;
 - xb1_0 surf_tap + FIXED ( 21160 0 ) FN ;
 - xg0 sbuf + PLACED ( 9200 0 ) N ;
 - clk + NET clk + DIRECTION INPUT + USE SIGNAL
   + PORT + LAYER met2 ( -55 -100 ) ( 55 100 )
   + PLACED ( 55 100 ) N ;""")
        target = self.path/"stretch"
        target.mkdir()
        taps = ["xb0_0", "xb1_0"]
        graph = connectivity(stretch(deck, taps))
        graph["stretch_taps"] = taps
        write_inputs(target, graph, .55)
        tcl = widen_tcl(self.path, target)
        self.assertIn("xb0_0 4600 0 R0 FIRM", tcl)
        self.assertIn("xdelay2_xb0_0 8280 0 MY FIRM", tcl)
        self.assertIn("xdelay1_xb0_0 10120 0 MY FIRM", tcl)
        self.assertIn("xb1_0 21160 0 MY FIRM", tcl)
        self.assertIn("xdelay2_xb1_0 19320 0 R0 FIRM", tcl)
        self.assertIn("xdelay1_xb1_0 17480 0 R0 FIRM", tcl)
        self.assertIn("xg0 9200 5440 MX PLACED", tcl)
        graph["cells"]["xdelay1_xb0_0"][1]["in"] = "b1_0"
        (target/"graph.json").write_text(json.dumps(graph))
        with self.assertRaisesRegex(ValueError, "resizing changed connectivity"):
            widen_tcl(self.path, target)

    def test_selected_stretch_only(self):
        deck = fixture(self.path, pairs=True)
        target = self.path/"selected"
        target.mkdir()
        names = ["xb1_0"]
        graph = connectivity(stretch(deck, names))
        graph["stretch_taps"] = names
        write_inputs(target, graph, .55)
        tcl = widen_tcl(self.path, target)
        self.assertIn("xdelay2_xb1_0 12880 5440 R180 FIRM", tcl)
        self.assertNotIn("xdelay2_xb0_0", tcl)
        graph["stretch_taps"] = names*2
        (target/"graph.json").write_text(json.dumps(graph))
        with self.assertRaisesRegex(ValueError, "invalid stretch tap"):
            widen_tcl(self.path, target)

    def test_multiple_shapes_and_flipped_pin(self):
        geometry = _geometry("""MACRO sbuf
 ORIGIN 0 0 ;
 SIZE 14.720 BY 5.440 ;
 PIN fast
  RECT 2.390 2.370 2.670 2.750 ;
  RECT 2.445 2.475 12.045 2.645 ;
 END fast
END sbuf""")
        self.assertEqual(geometry["sbuf"][2]["fast"], (2530, 2560))
        layout = Placement(self.path)
        layout.lef["surf_tx"] = (5520, 5440, {"launch": (350, 900)})
        self.assertEqual(layout.pin("xtx5:launch"), (212*460+350, 5440*2-900))

    def test_mirrored_placement_cost_matches_pin_coordinates(self):
        layout = Placement(self.path)
        name = "xtx0"
        boxes = _boxes(layout, name)
        graph = layout.graph
        for orient in ("N", "FS", "FN", "S"):
            layout.instances[name] = (10000, 10000, orient)
            expected = sum(_weight(w)*hpwl([layout.pin(k) for k in graph["nets"][w]])**2
                           for w in graph["cells"][name][1].values())
            self.assertEqual(_cost(boxes, *layout.instances[name]), expected)
