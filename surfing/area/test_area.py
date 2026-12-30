"""Offline geometry, device coverage and area accounting checks."""

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.area import estimate
from surfing.area.count import Library, inventory


class TestArea(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib = Library((estimate.SURF / p).read_text() for p in ("and.spice", "cells/dual.spice"))
        cls.saved = json.loads((estimate.HERE / "results.json").read_text())

    def test_recount(self):
        self.assertEqual(estimate.HD["sha256"]["measure_hd.py"],
                         estimate.digest(estimate.HERE / "measure_hd.py"))
        self.assertEqual(self.saved, estimate.report())

    def test_width_and_defaults(self):
        expand = self.lib.expand
        self.assertEqual(expand("Xa i y vdd inv")[1], (("n", .55), ("p", 1.1)))
        self.assertEqual(expand("Xb i y vdd inv wn=2.3")[1], (("n", 2.3), ("p", 4.6)))
        _, devices = expand("Xc t0 n0 t1 n1 f t2 n2 vdd sxor")
        self.assertEqual(len(devices), 30)
        self.assertAlmostEqual(sum(w for _, w in devices), 33.34)
        with self.assertRaises(ValueError):
            expand("Xc i y vdd inv wp=2.3")

    def test_reject_unaccounted_deck(self):
        for line in ["Xb i y vdd inv\nXb i y vdd inv",
                     "Cdelay result 0 3f", "M1 a b c d foo", "Cpad i 0 -4f"]:
            with self.subTest(line=line), self.assertRaises(ValueError):
                inventory("Title\n" + line, self.lib)

    def test_graph_coverage(self):
        g = dict(inputs=[], outputs=[], nodes=[dict(id=1, args=[0], op="sbuf")])
        line = "Title\nXg1 t0 n0 f1 t1 n1 vdd sbuf"
        inventory(line, self.lib, g)
        for edited in ["Title", line.replace("t0 n0", "n0 t0"), line.replace("f1", "0")]:
            with self.assertRaises(ValueError):
                inventory(edited, self.lib, g)

    def test_separate_loads(self):
        # Two small loads on separate wires cannot share one inverter.
        pad = estimate.pad_cost([2.3, 2.3])
        self.assertGreater(pad["area_um2"], estimate.pad_cost([4.6])["area_um2"])
        self.assertGreaterEqual(pad["proxy_ff"], pad["target_ff"])
        self.assertEqual(estimate.pad_cost([34.89864])["counts"], {"inv_8": 2})

    def test_complete_tile(self):
        row = self.saved["designs"]["tile"]
        groups = row["by_group"]
        self.assertEqual(row["data_gates"], sum(groups[k]["instances"] for k in estimate.DUAL))
        self.assertEqual(row["data_rails"], 4000)
        self.assertEqual(row["transistor_count"], 58728)
        self.assertEqual(row["boundary_flops"]["counts"], {"dfxtp_1": 104})
        self.assertEqual(row["pads"]["tree_pad"]["loads"], 308)
        self.assertAlmostEqual(row["pads"]["tree_pad"]["target_ff"], 9981.01104)
        self.assertAlmostEqual(row["deck_um2"], sum(g["area_um2"] for g in groups.values())
                               + sum(g["double_height_um2"] for g in row["pads"].values()))
        self.assertAlmostEqual(row["prefill_um2"], row["deck_um2"] +
                               row["boundary_flops"]["area_um2"] + row["boundary_clock"]["area_um2"])
        self.assertEqual(row["prefill_um2"], row["fixed_layout_sensitivity_um2"]["median"])

    def test_backbones(self):
        for depth, pair in self.saved["backbones"].items():
            self.assertEqual(pair["clocked"]["transistor_count"], 10*int(depth) + 16)
            self.assertEqual(pair["gasp"]["transistor_count"], 15*int(depth) + 21)
            self.assertEqual(pair["clocked"]["pad_ff"], pair["gasp"]["pad_ff"])

    def test_register_banks_and_clock_once(self):
        base = self.saved["grouped_tile"]
        sync = self.saved["registered_tile"]
        self.assertEqual(sync["root_drivers"]["counts"], {"clkbuf_4": 4, "clkdlybuf4s25_1": 4})
        self.assertEqual(sync["boundary_clock"], self.saved["references"]["tile_cm3100"]["clock"])
        self.assertAlmostEqual(sync["deck_um2"], base["prefill_um2"] + sync["root_drivers"]["area_um2"])
        self.assertEqual(sync["transistor_count"], base["transistor_count"]
                         + sum(sync[k]["fingers"] for k in ("boundary_flops", "boundary_clock", "root_drivers")))

    def test_full_route_macro_budget(self):
        from surfing.tile import run
        from surfing.wires import build

        deck = run.variant("tile", "v1b")["deck"]
        netlist = build.connectivity(deck)
        widths = netlist["widths"]
        for path, keys in [("cells.lef", estimate.DUAL), ("support.lef", set(estimate.SUPPORT.values()))]:
            build.read_macros((estimate.SURF/"layout"/path).read_text(), widths, keys)
        area = build.SITE*sum(widths[k] for k, _ in netlist["cells"].values())
        self.assertAlmostEqual(area, self.saved["grouped_tile"]["deck_um2"])

    def test_alternate_transmitters(self):
        from surfing.area import variants

        saved = json.loads((estimate.HERE/"variants.json").read_text())
        self.assertEqual(saved, variants.report())
        tapered = saved["tapered_fanout_850ps"]
        original = saved["variants"]["fanout"]["tile"]
        self.assertLess(tapered["gate_width_um"], original["gate_width_um"])
        self.assertEqual(tapered["prefill_um2"], original["prefill_um2"])
        for key in ("fanout", "fused"):
            row = saved["variants"][key]["tile"]
            self.assertEqual(row["counts"]["surf_tx4"], 64)
            self.assertEqual(row["data_rails"], 2*(256 + row["data_gates"]))
            self.assertAlmostEqual(row["prefill_um2"] - row["deck_um2"],
                                   self.saved["grouped_tile"]["prefill_um2"]
                                   - self.saved["grouped_tile"]["deck_um2"])
