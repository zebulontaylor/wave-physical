"""Offline checks for the scheduled arithmetic, extracted cell bindings and evidence."""

from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ROUTED = HERE.parents[1]/"build/surfing/compact_route/factor_balanced"
sys.path.insert(0, str(HERE.parents[1]))
from surfing.factor_graph import circuit, floorplan, physical, search, tile
from surfing.factor_graph.plan import VARIANTS, certify, schedule
from surfing.factor_graph.run import prepare, rebind_ladder
from surfing.tile.measure import expected
from surfing.tile.run import graph


class TestGraph(unittest.TestCase):
    def test_search(self):
        strict, guarded = VARIANTS["cut2"], VARIANTS["balanced"]
        self.assertEqual(search.fewest(strict), (58, strict.halves))
        self.assertEqual(search.fewest(guarded), (20, guarded.halves))
        self.assertEqual(search.explore(replace(guarded, extend=()))[0]["relays"], 15)
        free = search.explore(VARIANTS["tail"])
        self.assertEqual((len(free), free[0]["relays"]), (21, 12))

    def test_certificate(self):
        for plan in VARIANTS.values():
            g = schedule(plan)
            proof = certify(g)
            self.assertEqual((proof["depth"], proof["terms"], proof["max_sum"]), (11, 64, 900))
            self.assertTrue(max(proof["tap_loads"]) <= 64)
            g["outputs"][3], g["outputs"][4] = g["outputs"][4], g["outputs"][3]
            with self.assertRaises(ValueError):
                certify(g)

    def test_changed_term(self):
        g = schedule(VARIANTS["tail"])
        x, y = g["nodes"][0], g["nodes"][16]
        x["args"][0], y["args"][0] = y["args"][0], x["args"][0]
        with self.assertRaisesRegex(ValueError, "weighted partial products"):
            certify(g)

    def test_pulse_rules(self):
        g = schedule(VARIANTS["balanced"])
        g["nodes"][-1]["args"][0] = 64
        with self.assertRaisesRegex(ValueError, "bad gate edge"):
            certify(g)
        with self.assertRaisesRegex(ValueError, "endpoint schedule"):
            schedule(replace(VARIANTS["tail"], lead=3))

    def test_wire_relays(self):
        plan = VARIANTS["repaired"]
        before = schedule(replace(plan, relays=()))
        after = schedule(plan)
        self.assertEqual(before, schedule(VARIANTS["guard"]))
        self.assertEqual(len(after["nodes"])-len(before["nodes"]), 5)
        self.assertEqual(certify(after)["receiver_taps"], certify(before)["receiver_taps"])
        self.assertEqual(certify(after)["edge_counts"], {"0": 7, "1": 436, "2": 58})
        with self.assertRaisesRegex(ValueError, "after scheduling"):
            search.fewest(plan)
        with self.assertRaisesRegex(ValueError, "unknown relay"):
            schedule(replace(plan, relays=((300, 7),)))
        with self.assertRaisesRegex(ValueError, "invalid relay"):
            schedule(replace(plan, relays=((246, 6),)))
        folded = prepare("folded", 680)
        self.assertEqual(after, folded["graph"])
        self.assertIn("folded.spice", folded["cell_files"])
        self.assertNotIn("tight.spice", folded["cell_files"])
        self.assertEqual(folded["annotation"]["cell_area_um2"], 10049.6384)
        self.assertEqual(floorplan.minimum_square(folded["annotation"]["cell_area_um2"], 136), 128000)

    def test_inventory(self):
        current = circuit.inventory()
        self.assertEqual(json.loads((HERE/"candidates.json").read_text()), current)
        self.assertEqual(current["cut2"]["cell_area_um2"], 13207.6672)
        for name, r in current.items():
            self.assertEqual(round(sum(r["occupied_um2"].values()), 4), r["cell_area_um2"])
            self.assertEqual(r["counts"]["surf_tx2"], 32)
            self.assertEqual(r["counts"]["surf_rx"], 10)
            self.assertEqual(r["counts"]["surf_tap_240"], 1+VARIANTS[name].taps[-1])

    def test_placement_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"seed"
            g = physical.inputs(path, "balanced")
            self.assertEqual(g["cell_area_um2"], 11696.2176)
            self.assertEqual(g["physical_kinds"], circuit.circuit("balanced")[1]["physical_kinds"])
            self.assertIn("findInst xb0_neg0", physical.seed_tcl(g))
            self.assertNotIn("Cpad", (path/"source.spice").read_text())

    def test_route_inventory(self):
        route = json.loads((HERE/"route.json").read_text())
        _, physical_graph, inventory = circuit.circuit("balanced")
        for key in ("counts", "occupied_um2", "cell_area_um2", "ladder"):
            self.assertEqual(route[key], inventory[key])
        for key in ("dense_spice_sha256", "narrow_spice_sha256"):
            self.assertEqual(route[key], physical_graph[key])
        self.assertTrue(route["routed"])
        self.assertFalse(route["router_violations"])
        self.assertFalse(route["clearance"]["violations_nm"])
        self.assertEqual(route["routed_nets"], sum(route["nets"].values()))
        self.assertEqual(route["physical_cells"], sum(route["counts"].values()))
        self.assertEqual(route["deck_sha256"], route["sha256"]["source.spice"])
        self.assertEqual(route["placed_core_area_um2"], round(
            route["rows"]*route["sites_per_row"]*.46*5.44, 4))

    @unittest.skipUnless((ROUTED/"results.json").is_file(), "requires the local balanced route")
    def test_repack_prediction(self):
        preview = prepare("balanced", 680, route=ROUTED, repacked=True)
        placed = prepare("balanced", 680, route=ROUTED, placed=True)
        self.assertEqual(preview["deck"], placed["deck"])
        self.assertEqual(preview["annotation"]["prediction_sha256"],
                         placed["annotation"]["prediction_sha256"])

    def test_folded_placement(self):
        evidence = HERE/"evidence"
        source = json.loads((evidence/"foldedplacecarry.json").read_text())
        self.assertIn("input_separation", source["errors"])
        self.assertIn("sink_overlap", source["errors"])
        self.assertEqual(source["verdict"], "fail")
        self.assertEqual(source["read_words"], [0, 900, 511, 512, 511, 512])
        for path in evidence.glob("foldedplace*.json"):
            trial = json.loads(path.read_text())
            a = trial["annotation"]
            self.assertEqual(a["model"], "placement")
            self.assertEqual(a["coupling_caps"], 0)
            for key in ("route", "commands_sha256", "seed_sha256", "graph_sha256"):
                self.assertEqual(a[key], source["annotation"][key])
            p = a["preview"]
            core = round(p["rows"]*p["sites_per_row"]*.46*5.44, 4)
            self.assertEqual(p["placed_core_area_um2"], core)
            self.assertEqual(p["utilization"], round(a["cell_area_um2"]/core, 7))
            if trial["verdict"] == "pass":
                self.assertFalse(trial["errors"])
                self.assertTrue(trial["guarded_read_ps"])
                self.assertEqual(trial["read_words"], [graph.reference("dot4", w)
                                                       for w in trial["source"]["words"]])
                self.assertGreater(trial["inputs_at_half_supply"]["all"]["gap"]["ps"], 0)

    def test_balanced_route_evidence(self):
        route = json.loads((HERE/"route.json").read_text())
        for path in (HERE/"evidence").glob("*rc.json"):
            r = json.loads(path.read_text())
            a = r["annotation"]
            if a["route"] != "factor_balanced":
                continue
            self.assertEqual(a["model"], "coupled")
            self.assertTrue(a["coupled"])
            for key, source in (("graph", "graph.json"), ("placement", "placed.def"),
                                ("spef", "routed.spef")):
                self.assertEqual(a[key+"_sha256"], route["sha256"][source])
            self.assertEqual(a["generated_masters"], route["physical_cells"])
            self.assertEqual(a["cell_area_um2"], route["cell_area_um2"])
            self.assertEqual(a["coupling_caps"], 6298)
            self.assertEqual(a["resistors"], 1978)
            self.assertEqual(a["logic_graph_sha256"], circuit.circuit(a["variant"])[2]["graph_sha256"])
            self.assertEqual("substitutions" in a, a["variant"] != route["topology"])
        evidence = HERE/"evidence"
        standard = json.loads((evidence/"balancedrc.json").read_text())
        self.assertEqual(standard["verdict"], "pass")
        self.assertFalse(standard["errors"])
        self.assertEqual(standard["guarded_read_ps"], [1900])
        self.assertEqual(standard["read_words"], [0, 900, 123, 552, 471, 471])
        self.assertGreater(standard["tx_lead_ps"], standard["step_ps"])
        for group in ("all", "same_tap"):
            margins = standard["inputs_at_half_supply"][group]
            self.assertGreater(min(margins[k]["ps"] for k in ("overlap", "gap")), standard["step_ps"])
        stress = json.loads((evidence/"guardcarryrc.json").read_text())
        self.assertEqual(stress["verdict"], "fail")
        self.assertLess(stress["inputs_at_half_supply"]["all"]["gap"]["ps"], 0)
        self.assertFalse(stress["guarded_read_ps"])
        stress = json.loads((evidence/"balancedcarryrc.json").read_text())
        self.assertEqual(stress["verdict"], "fail")
        self.assertEqual(stress["errors"]["receiver_missing"], 3)
        self.assertEqual(stress["required_read_ps"], 1900)
        self.assertFalse(stress["common_q_bands_ps"])
        unsafe = json.loads((evidence/"phasecarryrc.json").read_text())
        self.assertEqual(unsafe["verdict"], "fail")
        self.assertEqual(unsafe["read_words"], [0, 900, 511, 512, 511, 512])
        self.assertIn("input_separation", unsafe["errors"])
        self.assertLess(unsafe["inputs_at_half_supply"]["same_tap"]["gap"]["ps"], 0)

    def test_rebind(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"seed"
            original = physical.inputs(path, "balanced")
            _, proposed, _ = circuit.circuit("guard")
            lef = (path/"cells.lef").read_text()
            changes = rebind_ladder(original, proposed, lef)
            self.assertEqual(len(changes), 10)
            with self.assertRaisesRegex(ValueError, "changed cell geometry"):
                rebind_ladder(original, proposed, lef.replace("SIZE 1.840", "SIZE 1.380"))
            proposed["physical_kinds"]["xg64"] = "sxor"
            with self.assertRaisesRegex(ValueError, "non-ladder instance"):
                rebind_ladder(original, proposed, lef)

    def test_tile(self):
        rng = Random(733)
        for variant in ("tail", "balanced", "guard", "folded"):
            dot, _, summary = circuit.circuit(variant)
            assembly, netlist, inventory = tile.assemble(variant)
            g = assembly["graph"]
            self.assertEqual(tile.certify_tile(g), [certify(dot["graph"])]*4)
            self.assertEqual(len(netlist["ports"]), 106)
            self.assertEqual(inventory["counts"], {k: 4*n for k, n in summary["counts"].items()})
            for word in [0, 2**64-1] + [rng.getrandbits(64) for _ in range(48)]:
                truth = expected(g, word)
                got = sum(truth[v] << i for i, v in enumerate(g["outputs"]))
                self.assertEqual(got, graph.reference("tile", word))
            g["outputs"][20] = g["outputs"][10]
            with self.assertRaisesRegex(ValueError, "nonlocal receiver"):
                tile.certify_tile(g)

    def test_tile_drivers(self):
        d = prepare("balanced", 680, tile=True, carry=True)
        self.assertEqual(len(d["groups"]), 128)
        self.assertEqual(d["annotation"]["generated_masters"], 1336)
        self.assertEqual(d["annotation"]["cell_area_um2"], 46784.8704)
        results = [graph.reference("tile", w) >> 10 & 1023 for w in d["source"]["words"]]
        self.assertEqual(results, [0, 900, 511, 512, 511, 512])

    def test_matching_nominal_bursts(self):
        evidence = HERE/"evidence"
        cases = {"guard680": 1720, "guardcarry": 1720, "guardtile": 1720,
                 "folded680": 1790, "foldedcarry": 1790, "foldedtile": 1790}
        for name, delay in cases.items():
            copies = 4 if name.endswith("tile") else 1
            gates, shared = (209, 5) if name.startswith("folded") else (204, 4)
            record = json.loads((evidence/(name+".json")).read_text())
            self.assertEqual(record["verdict"], "pass")
            self.assertEqual(record["source"]["period_ps"], 680)
            if name != "foldedcarry":
                self.assertEqual(record["required_read_ps"], delay)
            self.assertIn(delay, record["guarded_read_ps"])
            self.assertTrue(any(a <= delay-20 and b >= delay+20 for a, b in record["common_q_bands_ps"]))
            self.assertGreater(record["tx_lead_ps"], record["step_ps"])
            self.assertGreater(record["min_old_arithmetic_pending"], 0)
            self.assertGreater(record["min_old_arithmetic_high"], 0)
            self.assertGreaterEqual(record["data_extrema"]["lowest_peak"]["v"], 1.62)
            self.assertLess(record["data_extrema"]["highest_trough"]["v"], .18)
            margins = record["inputs_at_half_supply"]
            self.assertEqual(margins["incomplete"], [])
            self.assertEqual(margins["all"]["events"], 6*gates*copies)
            self.assertEqual(margins["same_tap"]["events"], 6*shared*copies)
            for bank in ("all", "same_tap"):
                self.assertGreater(margins[bank]["gap"]["ps"], record["step_ps"])
                self.assertGreater(margins[bank]["overlap"]["ps"], record["step_ps"])
        miss = json.loads((evidence/"balancedcarry.json").read_text())
        self.assertEqual(miss["verdict"], "fail")
        self.assertEqual(miss["data_extrema"]["lowest_peak"]["pin"], "n265")
        self.assertFalse(miss["guarded_read_ps"])

    def test_nominal_evidence(self):
        for path in (HERE/"evidence").glob("*.json"):
            r = json.loads(path.read_text())
            if r["annotation"]["model"] != "nominal":
                continue
            d = prepare(r["annotation"]["variant"], r["source"]["period_ps"],
                        carry="carry" in path.name, tile=r["coverage"]["receivers"] == 40)
            self.assertEqual(r["deck_sha256"], sha256(d["deck"].encode()).hexdigest())
            self.assertEqual(d["annotation"], r["annotation"])
            for lib, text in d["cell_files"].items():
                self.assertEqual(sha256(text.encode()).hexdigest(), r["includes_sha256"][lib])
            if r["verdict"] == "pass":
                self.assertFalse(r["errors"])
                self.assertIn(r.get("required_read_ps", r["guarded_read_ps"][0]), r["guarded_read_ps"])
                self.assertEqual(r["read_words"], [graph.reference(d["name"], w)
                                                  for w in d["source"]["words"]])
                for group in ("all", "same_tap"):
                    stats = r["inputs_at_half_supply"][group]
                    self.assertGreater(min(stats[k]["ps"] for k in ("gap", "overlap")), 0)
            else:
                self.assertTrue(r["errors"])


if __name__ == "__main__":
    unittest.main()
