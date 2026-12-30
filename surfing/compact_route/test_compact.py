"""Check the compact floorplan and its source geometry without OpenROAD."""

from pathlib import Path
import json
from hashlib import sha256
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_route import audit, refine, route
from surfing.grouping.group import Placement
from surfing.wires import build
from surfing.wires.clearance import cell_edges
from surfing.wires.report import digest, group


class CompactChecks(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)

    def test_cut2_uses_the_dense_parity_cell_and_original_transmitter(self):
        folder = self.work / "test"
        graph = route.inputs(folder, "cut2", "short")
        self.assertEqual(graph["deck_sha256"], digest(folder / "source.spice"))
        actual = (folder / "cells.lef").read_text()
        for kind in route.DATA:
            self.assertEqual(build.macro_text(actual, kind),
                             build.macro_text((route.DENSE / "short.lef").read_text(), kind))
        self.assertEqual(build.macro_text(actual, "surf_tx4"),
                         build.macro_text((route.LAYOUT / "alternate.lef").read_text(), "surf_tx4"))
        self.assertFalse(any(edge for w, h, edge in cell_edges(actual).values()))
        self.assertEqual(set(graph["ports"]), {f"d{i}" for i in range(64)}
                         | {f"q{i}" for i in range(40)} | {"clk", "clear"})
        self.assertEqual(sum(graph["counts"].values()), 1580)
        self.assertEqual(graph["cell_area_um2"], 59076.6592)
        self.assertEqual(graph["counts"]["sxor3"], 216)

    def test_area_accounts_for_every_site(self):
        for topology, profile, expected in [("cut2", "joined", 54232.0128),
                                            ("pruned", "short", 61228.7232)]:
            graph = route.inputs(self.work / topology, topology, profile)
            terms = audit.components(graph["counts"], graph["widths"])
            self.assertEqual(set(terms), {"timing", "io", "logic", "pad"})
            self.assertAlmostEqual(sum(terms.values()), expected)
        with self.assertRaises(KeyError):
            audit.components({"unknown": 2}, {"unknown": 10})

    def test_sizing_changes_devices_but_preserves_the_routing_view(self):
        short, strong = (route.check_drawn(k) for k in ("short", "strong"))
        self.assertEqual(digest(short), digest(strong))
        self.assertNotEqual(digest(short.with_suffix(".spice")), digest(strong.with_suffix(".spice")))

    def test_inset_changes_coordinates_but_preserves_all_connections(self):
        small = route.inputs(self.work / "inset", "cut2", "inset")
        large = route.inputs(self.work / "short", "cut2", "short")
        for key in ("deck_sha256", "nets", "ports", "branches", "counts", "cells"):
            self.assertEqual(small[key], large[key])
        self.assertNotEqual(small["layout_sha256"], large["layout_sha256"])
        self.assertEqual(small["cell_area_um2"], 51809.6896)
        self.assertTrue(all(small["widths"][k] + 3 == large["widths"][k] for k in route.DATA))
        self.assertFalse(any(edge for w, h, edge in
                             cell_edges((self.work/"inset/cells.lef").read_text()).values()))

    def test_generated_dot_keeps_branch_wiring_and_prices_every_active_master(self):
        ref = route.inputs(self.work/"dot", "cut2", "inset", design="dot4")
        for profile, area in (("auto", 15905.2544), ("tight", 13207.6672)):
            folder = self.work / profile
            graph = route.inputs(folder, "cut2", profile, design="dot4", controls=True)
            self.assertEqual(graph["cell_area_um2"], area)
            self.assertEqual(graph["physical_kinds"]["xb0_neg0"], "inv_055")
            self.assertEqual(graph["physical_kinds"]["xb0_clk4"], "inv_095")
            self.assertEqual(graph["physical_kinds"]["xb0_clk5"], "inv_115")
            self.assertEqual(graph["physical_kinds"]["xb0_0"], "surf_tap_240")
            for key in ("cells", "nets", "branches", "ports", "deck_sha256"):
                self.assertEqual(graph[key], ref[key])
            text = (folder / "cells.lef").read_text()
            active = 0
            for lib, names in {profile: route.DATA, **route.control_groups(graph)}.items():
                models = (route.AUTO / (lib+".lef")).read_text()
                for name in names:
                    self.assertEqual(build.macro_text(text, name), build.macro_text(models, name))
                    active += graph["counts"][name]
            self.assertEqual(active, 387)
            self.assertEqual(sum(graph["counts"].values()), 415)
            self.assertFalse(any(edge for _, _, edge in cell_edges(text).values()))

    def test_mirror_keeps_sites_and_moves_parity_pins_off_power_stacks(self):
        test = self.work / "case"
        test.mkdir()
        names = {"a": [0, 0, "N"], "b": [0, 5440, "FS"], "c": [20000, 0, "FN"],
                 "d": [20000, 5440, "S"], "e": [40000, 0, "N"]}
        (test/"cells.lef").write_bytes(route.check_drawn("inset").read_bytes())
        graph = dict(cells={k: ["sxor3", {}] for k in names}, ports={})
        (test/"graph.json").write_text(json.dumps(graph))
        text = "UNITS DISTANCE MICRONS 1000 ;\n"
        for name, (x, y, orient) in names.items():
            text += f" - {name} sxor3 + PLACED ( {x} {y} ) {orient} ;\n"
        for centre in (5060, 23230):
            text += f"NEW met3 330 + SHAPE DRCFILL ( {centre-790} 5440 ) ( {centre+790} 5440 )\n"
        (test/"placed.def").write_text(text)
        layout = Placement(test)
        self.assertEqual(refine.clear_outputs(layout, text), dict(a=690, b=690, c=-240, d=-240))
        self.assertFalse(refine.clear_outputs(layout, text))
        for k, (x, y, _) in names.items():
            self.assertEqual(layout.instances[k][:2], (x, y))
        self.assertEqual([layout.instances[k][2] for k in names], ["FN", "S", "N", "FS", "N"])
        with self.assertRaises(ValueError):
            refine.clear_outputs(layout, "")

    def test_folded_dot_matches_measured_masters_and_original_seed(self):
        case = json.loads((route.HERE/"folded/dot4_folded.json").read_text())
        seed = json.loads((route.HERE/"dot4_tight.json").read_text())
        self.assertEqual(case["seed_sha256"], seed["sha256"]["placed.def"])
        self.assertEqual(case["seed_spef_sha256"], seed["sha256"]["routed.spef"])
        self.assertEqual(case["sha256"]["layout.lef"], digest(route.check_drawn("folded")))
        self.assertEqual(case["sha256"]["support.lef"], seed["sha256"]["support.lef"])
        self.assertEqual(case["router_violations"], 0)
        self.assertTrue(case["padfree"] and case["compacted"])
        self.assertEqual(case["counts"], {k: n for k, n in seed["counts"].items()
                                          if not k.startswith("pad")})
        self.assertEqual((case["physical_cells"], case["routed_nets"], case["sink_pins"]),
                         (387, 754, 1529))
        self.assertEqual(audit.components(case["counts"], case["widths"]), case["occupied_um2"])
        self.assertAlmostEqual(case["cell_area_um2"], 10978.0288)
        self.assertAlmostEqual(case["placed_core_area_um2"], 24*291*build.SITE)

    def test_joint_library_reprices_the_same_387_masters(self):
        from surfing.pack_rows.route import CONTROL
        dot = json.loads((route.HERE/"folded/dot4_folded.json").read_text())
        counts = dot["counts"]
        support = set(counts) - set(route.DATA)
        widths = dict(dot["widths"])
        build.read_macros(route.check_drawn("relay_and").read_text(), widths, route.DATA)
        self.assertAlmostEqual(sum(audit.components(counts, widths).values()), 10482.5536)
        build.read_macros(route.check_library(CONTROL, support).read_text(), widths, support)
        self.assertTrue(all(widths[k] <= dot["widths"][k] for k in counts))
        self.assertAlmostEqual(sum(audit.components(counts, widths).values()), 10009.6)

    def test_unrouted_controls_keep_their_residual_violations(self):
        for path in (route.HERE / "diagnostics").glob("*.json"):
            row = json.loads(path.read_text())
            self.assertFalse(row["routed"])
            self.assertNotIn("routed.spef", row["sha256"])
            if row["residual"] is None:
                self.assertTrue(row["interrupted"])
                self.assertGreater(row["exit_code"], 0)
                self.assertGreater(list(row["drc_by_iteration"].values())[-1], 0)
                self.assertIn("Viol/Layer", row["last_completed_drc"][0])
                continue
            self.assertGreater(len(row["residual"]), 0)
            self.assertEqual(len(row["residual"]), list(row["drc_by_iteration"].values())[-1])
            if path.stem == "cut2_inset":
                for conflict in row["residual"]:
                    driver, = conflict["drivers"]
                    name, port = driver.split(":")
                    self.assertEqual((conflict["drivers"][driver], port), ("sxor3", "yf"))
                    self.assertIn(name, row["parity_stack_offsets_nm"])

    def test_unmatched_rails_are_rejected(self):
        graph = route.inputs(self.work / "flow", "cut2", "short")
        rc = {n: dict(cap_ff=3.) for n, pins in graph["nets"].items()
              if len(pins) > 1 and group(n) == "data"}
        self.assertEqual(audit.rail_loads(graph, rc)["pair_delta_ff"]["n"], 1224)
        del rc["t260"]
        with self.assertRaises(ValueError):
            audit.rail_loads(graph, rc)

    def test_port_archive_is_bound_to_the_routed_designs(self):
        ports = json.loads((route.HERE/"ports.json").read_text())
        self.assertEqual(set(ports), {"cut2_tx2", "dot4_tight"})
        for name, data in ports.items():
            audit = json.loads((route.HERE/(name+".json")).read_text())
            self.assertEqual(data["routed_spef_sha256"], audit["sha256"]["routed.spef"])
            for kind in ("input", "output", "control"):
                wires = [record for net, record in data["nets"].items() if group(net)==kind]
                stats = audit["statistics"][kind]
                self.assertEqual(len(wires), stats["cap_ff"]["n"])
                self.assertAlmostEqual(max(w[1] for w in wires), stats["cap_ff"]["maximum"], places=5)
                resistance = max(max(w[3].values()) for w in wires)
                self.assertAlmostEqual(resistance, stats["max_res_ohm"]["maximum"], places=5)

    def test_routed_archive_matches_geometry(self):
        for path in sorted(route.HERE.glob("*.json")):
            if path.name == "ports.json":
                continue
            row = json.loads(path.read_text())
            self.assertTrue(row["routed"])
            self.assertEqual(row["router_violations"], 0)
            self.assertFalse(row["clearance"]["violations_nm"])
            self.assertEqual(sum(row["nets"].values()), row["routed_nets"])
            self.assertEqual(row["fanout_sha256"], digest(route.SURF / "wires/fanout.json"))
            dots = 4 if row["design"] == "tile" else 1
            self.assertEqual(row["rail_loads"]["wire_ff"]["tx"]["n"], dots * 128)
            self.assertEqual(row["rail_loads"]["wire_ff"]["logic"]["n"], dots * 484)
            self.assertEqual(sum(row["counts"].values()), row["physical_cells"])
            self.assertEqual(audit.components(row["counts"], row["widths"]), row["occupied_um2"])
            self.assertAlmostEqual(sum(row["occupied_um2"].values()), row["cell_area_um2"])
            self.assertAlmostEqual(build.SITE * row["sites_per_row"] * row["rows"],
                                   row["placed_core_area_um2"])
            for key, count in row["nets"].items():
                self.assertEqual(row["statistics"][key]["cap_ff"]["n"], count)
            if row["topology"] == "local_tx2":
                dot = json.loads((path.parent/(row["seed"]+".json")).read_text())
                self.assertEqual(row["seed_sha256"], dot["sha256"]["placed.def"])
                self.assertEqual(row["seed_spef_sha256"], dot["sha256"]["routed.spef"])
                self.assertEqual(row["sha256"]["cells.lef"], dot["sha256"]["cells.lef"])
                self.assertEqual(row["counts"], {k: n*4 for k, n in dot["counts"].items()})
                continue
            folder = self.work / path.stem
            graph = route.inputs(folder, row["topology"], row["profile"], design=row["design"],
                                 utilization=row["target_utilization"], controls="control_profile" in row)
            files = ["cells.lef", "floorplan.tcl"]
            script = build.route_script(row.get("iteration_reports", False))
            self.assertEqual(sha256(script.encode()).hexdigest(), row["sha256"]["route.tcl"])
            self.assertEqual(row["sha256"]["source.spice"], row["deck_sha256"])
            if row.get("placement_algorithm") == "matched":
                dot = json.loads((path.parent/(row["seed"]+".json")).read_text())
                self.assertEqual(row["seed_spef_sha256"], dot["sha256"]["routed.spef"])
                self.assertEqual(row["changed_leaves"], 0)
                for name in ("cells.lef", "source.spice", "graph.v", "floorplan.tcl"):
                    self.assertEqual(row["sha256"][name], dot["sha256"][name])
            elif row["repacked"]:
                self.assertGreater(row["changed_leaves"], 0)
            else:
                files += ["graph.v", "source.spice"]
                self.assertEqual(graph["deck_sha256"], row["deck_sha256"])
                self.assertEqual(row["changed_leaves"], 0)
            self.assertEqual(graph["dense_spice_sha256"], row["dense_spice_sha256"])
            self.assertEqual(graph["counts"], row["counts"])
            self.assertEqual(sum(len(p) - 1 for p in graph["nets"].values()), row["sink_pins"])
            for name in files:
                self.assertEqual(digest(folder / name), row["sha256"][name])


if __name__ == "__main__":
    unittest.main()
