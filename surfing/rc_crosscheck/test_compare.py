"""Offline checks for the two capacitor inventories and the pin mapping."""

from pathlib import Path
import json
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.rc_crosscheck import compare as c


class Accounting(unittest.TestCase):
    def test_explicit_units(self):
        self.assertAlmostEqual(c.ff("1.29284p"), 1292.84)
        self.assertAlmostEqual(c.ff("1.29284f"), 1.29284)
        for value in ("-0.2f", "0", "nanp", "infp", "1.2e-15", "1.2pf"):
            with self.assertRaises(ValueError):
                c.ff(value)

    def test_incident_c_and_stored_cards(self):
        caps = [("a", "0", 1), ("vdd", "a", 2), ("a", "b", 3),
                ("a", "xg1_u", 4), ("vdd", "0", 100), ("xg1_u", "0", 1)]
        rows = c.incident(caps, {"a", "b"})
        self.assertEqual(rows["a"].total(), 10)
        self.assertEqual(rows["b"].total(), 3)
        totals = c.inventory(caps, {"a", "b"}, rows)
        self.assertEqual(totals["unique_total_ff"], 111)
        self.assertEqual(totals["graph_nets"]["incident_ff"], 13)
        self.assertEqual(totals["graph_nets"]["signal_ff"], 6)
        self.assertEqual(totals["graph_nets"]["internal_ff"], 4)
        with self.assertRaisesRegex(ValueError, "self-coupling"):
            c.incident([("a", "a", 1)], {"a"})

    def test_collapse_resistors_and_exclude_q(self):
        graph = dict(nets={"a":{"a":"output", "xg1:i":"input"},
                           "b":{"xg1:o":"output"}}, ports={"a":"input"}, branches={})
        deck = "Test\n" + "".join(f"Cq{i} q{i} 0 6f\n" for i in range(10))
        deck += "Rrc0 a rc0 10\nRrc1 rc0 pin_xg1_i 7\nCrc0 rc0 b 1.5f\n"
        owners, caps = c.bind_wires(graph, deck)
        self.assertEqual(owners["rc0"], "a")
        self.assertEqual(caps, [("a", "b", 1.5)])
        with self.assertRaisesRegex(ValueError, "shorts"):
            c.bind_wires(graph, deck+"Rrc2 rc0 b 1\n")
        with self.assertRaisesRegex(ValueError, "unexpected"):
            c.bind_wires(graph, deck+"Cwire0 rc0 0 1f\n")

    def test_no_second_copy_of_coupling(self):
        caps = [("a", "b", 3)]
        rc = {n:dict(ground_ff=0, coupling_ff=3) for n in ("a", "b")}
        annotation = dict(ground_ff=0, coupling_ff=3, coupled=True)
        c.check_annotation(c.incident(caps, rc), rc, annotation)
        with self.assertRaisesRegex(ValueError, "mismatched"):
            c.check_annotation(c.incident(caps*2, rc), rc, annotation)

    def test_source_drain_exchange_keeps_diffusion_geometry(self):
        def parse(diff, geometry):
            return c.parse_cards([f"m0 {diff} 0 n l=.15 w=1 {geometry}".split()])[1]
        left = parse("a g b", "ad=.3 pd=3 as=.2 ps=2")
        self.assertEqual(left, parse("b g a", "as=.3 ps=3 ad=.2 pd=2"))
        self.assertNotEqual(left, parse("b g a", "as=.4 ps=3 ad=.2 pd=2"))


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.results = json.loads((c.HERE/"results.json").read_text())

    def test_matched_inputs(self):
        for p in (c.SURF/"assembly/padfree.json", c.SURF/"assembly/padfree_export.json",
                  c.SURF/"padfree/evidence/routed_tt640.json", c.estimate.DEFAULT, c.guide.DEFAULT):
            self.assertEqual(c.digest(p), self.results["references"][p.name])
        self.assertEqual(self.results["matched_mos"], 4968)
        self.assertEqual(self.results["graph_nets"], 759)
        self.assertEqual(self.results["loaded"]["count"]+len(self.results["unloaded"]), 759)

    def test_charge_balances(self):
        totals = self.results["inventory"]
        for key, value in totals["composed"]["graph_nets"].items():
            self.assertAlmostEqual(value, totals["isolated_cells"]["graph_nets"][key]
                                   + totals["openrcx"]["graph_nets"][key], places=5)
        for item in totals.values():
            self.assertAlmostEqual(item["unique_total_ff"], item["rail_pair_ff"]
                                   + item["to_rail_ff"] + item["mutual_once_ff"], places=5)
            rows = item["graph_nets"]
            self.assertAlmostEqual(rows["incident_ff"], rows["vss_ff"]+rows["vdd_ff"]
                                   + rows["signal_ff"]+rows["internal_ff"], places=5)

    def test_timing_delta(self):
        timing = self.results["timing"]
        self.assertEqual(timing["count"], 98)
        self.assertEqual(timing["count"], timing["flat_higher"])
        worst = self.results["examples"][timing["worst_net"]]
        self.assertEqual(timing["worst_net"], "p0_1_l0")
        self.assertAlmostEqual(timing["flat_minus_composed_ff"],
                               worst["flat"]["incident_ff"]-worst["composed"]["incident_ff"],
                               places=5)

    def test_packed_control(self):
        packed = json.loads((c.HERE/"pack134.json").read_text())
        for source in c.sources("pack134"):
            self.assertEqual(c.digest(source), packed["references"][source.name])
        self.assertEqual(packed["matched_mos"], self.results["matched_mos"])
        self.assertEqual(packed["inventory"]["isolated_cells"],
                         self.results["inventory"]["isolated_cells"])
        self.assertEqual(packed["timing"]["flat_higher"], 98)
        false, true = (packed["examples"][n] for n in ("n139", "t139"))
        for model in ("composed", "flat"):
            self.assertGreater(false[model]["incident_ff"]-true[model]["incident_ff"], 20)

    def test_folded_control(self):
        folded = json.loads((c.HERE/"folded.json").read_text())
        for source in c.sources("folded"):
            self.assertEqual(c.digest(source), folded["references"][source.name])
        self.assertEqual(folded["matched_mos"], self.results["matched_mos"])
        self.assertIn("imported.guide", folded["sha256"])
        self.assertEqual(folded["graph_nets"], self.results["graph_nets"])
        ref = json.loads(c.sources("folded")[0].read_text())
        for file in ("graph.json", "routed.spef"):
            tag = "graph_sha256" if file == "graph.json" else "spef_sha256"
            self.assertEqual(ref["annotation"][tag], folded["sha256"][file])
