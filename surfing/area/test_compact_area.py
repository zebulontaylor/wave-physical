"""Check geometry, device counts and equal-interface costs of the smaller tiles."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.area import compact, dense, interface
from surfing.area.fanout import drawings, load
from surfing.compact.design import circuit, shorten


class TestCompactArea(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.first = load("area/compact.json")
        cls.second = load("area/dense.json")

    def test_recount(self):
        self.assertEqual(self.first, compact.report())
        self.assertEqual(self.second, dense.report())

    def test_cell_budget(self):
        base = load("area/fanout.json")["fanout"]["tile"]
        self.assertEqual(self.first["designs"]["fanout"]["prefill_um2"], base["prefill_um2"])
        for study in (self.first, self.second):
            for name, row in study["designs"].items():
                with self.subTest(name):
                    self.assertAlmostEqual(row["deck_um2"] + base["flop_um2"] + base["clock_um2"],
                                           row["prefill_um2"])
                    self.assertAlmostEqual(sum(row["area_um2"].values()), row["prefill_um2"])
                    for key, ref in study["controls"].items():
                        self.assertAlmostEqual(row["parity_period_ps"][key],
                                               ref["period_ps"]*ref["prefill_um2"]/row["prefill_um2"],
                                               delta=.000051)

    def test_different_includes_same_connectivity(self):
        control = self.first["designs"]["pruned"]
        rows = self.second["designs"]
        for name in ("pruned_primary", "pruned_single", "pruned_short"):
            self.assertEqual(rows[name]["deck_sha256"], control["connected_decks_sha256"]["tt_480ps"])
            self.assertNotEqual(rows[name]["library_sha256"]["dual.spice"],
                                control["source_sha256"]["cells/dual.spice"])
        self.assertEqual(control["transistor_count"] - rows["pruned_primary"]["transistor_count"], 14*1028)
        self.assertEqual(rows["pruned_primary"]["transistor_count"] - rows["pruned_single"]["transistor_count"],
                         2*292)
        self.assertEqual(rows["pruned_single"]["transistor_count"] - rows["pruned_short"]["transistor_count"],
                         4*280)

    def test_terminal_footprints(self):
        graph = circuit("pruned", 480)["graph"]
        self.assertEqual(shorten(graph, 8), shorten(graph, graph["depth"]))
        short = self.second["designs"]["cut2_short"]
        self.assertEqual(short["counts"]["sbuf"], 232)
        self.assertEqual(short["transistor_count"], 18064)
        self.assertEqual(short["prefill_um2"], self.second["terminal_sweep"]["2"]["prefill_um2"])
        self.assertGreater(self.second["terminal_sweep"]["8"]["prefill_um2"],
                           self.second["controls"]["pipe2d"]["parity_at_480ps_um2"])

    def test_equal_schematic_different_drawings(self):
        rows = self.second["designs"]
        large = rows["cut2_strong"]
        for key, sites in (("cut2_joined", 2), ("cut2_inset", 3)):
            row = rows[key]
            for tag in ("counts", "graph_sha256", "tt_480_plus70_deck_sha256", "library_sha256",
                        "transistor_count", "gate_width_um"):
                self.assertEqual(row[tag], large[tag])
            self.assertNotEqual(row["extracted_replacements_sha256"], large["extracted_replacements_sha256"])
            self.assertAlmostEqual(large["deck_um2"] - row["deck_um2"], 968*sites*.46*5.44)

    def test_restored_relays(self):
        base = self.second["designs"]["cut2_inset"]
        tail = self.second["designs"]["tail3_inset"]
        self.assertEqual(tail["counts"]["sbuf"], 248)
        self.assertEqual((tail["pads"], tail["pad_ff"]), (116, 1966.34568))
        self.assertAlmostEqual(tail["area_um2"]["relays"]-base["area_um2"]["relays"],
                               16*11*.46*5.44)
        self.assertAlmostEqual(tail["prefill_um2"]-base["prefill_um2"], 400.384)
        layouts, masters, _ = drawings()
        narrow = dense.count("tail3_w095", "inset", {"inset":dense.checked_cells("inset")},
                             layouts, masters, self.first)
        self.assertEqual(narrow["counts"]["spine_inv_wn0.95"], 96)
        self.assertEqual(tail["counts"]["spine_inv_wn1.15"], 96)
        self.assertEqual(narrow["area_um2"], tail["area_um2"])

    def test_boundary_alternatives(self):
        budgets = interface.budgets()
        self.assertAlmostEqual(budgets["buffered"] - budgets["common"], 70.0672)
        self.assertAlmostEqual(budgets["latched"] - budgets["common"], 12*7.5072 - 64*5.0048)
        row = self.second["designs"]["cut2_inset"]
        self.assertAlmostEqual(row["deck_um2"] + budgets["common"], row["prefill_um2"])
