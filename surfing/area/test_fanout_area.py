"""Check the 1.15 µm estimates against the connected decks and extracted views."""

from decimal import Decimal
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.area import fanout
from surfing.layout.compare import combine_parallel, flatten, read


class TestFanoutArea(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.saved = fanout.load("area/fanout.json")

    def test_replay(self):
        self.assertEqual(self.saved, fanout.report())

    def test_new_layout_equivalence(self):
        ref = read((fanout.SURF/"and.spice").read_text() +
                   (fanout.SURF/"pseudo/relay.spice").read_text())
        for stem, alias, model, args in (("taper", "inv_115", "inv", {"wn": Decimal("1.15")}),
                                         ("relay", "psbuf", "psbuf", {})):
            text = (fanout.LAYOUT/f"{stem}.spice").read_text()
            circuit = read("\n".join(line for line in text.splitlines() if not line.startswith("C")))
            self.assertEqual(circuit[alias][0], ref[model][0])
            devices = list(flatten(circuit, alias))
            row = fanout.load(f"layout/{stem}.json")["cells"][alias]
            self.assertEqual(len(devices), row["drawn_fets"])
            self.assertCountEqual(combine_parallel(devices), combine_parallel(flatten(ref, model, args)))

    def test_taper_and_area(self):
        base = fanout.load("area/variants.json")["tapered_fanout_850ps"]
        tile = self.saved["fanout"]["tile"]
        self.assertEqual(tile["prefill_um2"], base["prefill_um2"])
        self.assertAlmostEqual(tile["gate_width_um"] - base["gate_width_um"], 120*3*(1.15-.95))
        self.assertEqual(tile["graph_sha256"], base["graph_sha256"])
        for name, spines, transmitter in (("dot4", 1, "surf_tx2"), ("tile", 4, "surf_tx4")):
            row = self.saved["fanout"][name]
            self.assertEqual(set(row["connected_decks_sha256"]), set(self.saved["timing_profiles"]))
            counts = row["counts"]
            self.assertEqual(counts[transmitter], row["input_bits"])
            self.assertEqual(counts["surf_rx"], row["output_bits"])
            self.assertEqual(counts["surf_tap"], 15*spines)
            self.assertEqual(counts["spine_inv_wn0.8"], 4*spines)
            self.assertEqual(counts["spine_inv_wn1.15"], 30*spines)
            self.assertAlmostEqual(row["deck_um2"], row["drawn_cells_um2"]+row["pad_um2"])
            self.assertAlmostEqual(row["prefill_um2"], row["deck_um2"]+row["clock_um2"]+row["flop_um2"])

    def test_separate_graphs(self):
        prior = fanout.load("area/variants.json")["variants"]
        for name in ("tile", "dot4"):
            rows = self.saved["replacements"]
            keeper, relay = rows["keeper"][name], rows["relay"][name]
            self.assertEqual(keeper["schematic_mos"], prior["fused"][name]["transistor_count"]
                             + 2*keeper["replacements"])
            self.assertEqual(keeper["delta_um2"], 0)
            self.assertEqual(relay["deck_sha256"],
                             fanout.load("pseudo/areas.json")[name]["psbuf"]["source_sha256"]["run.sp"])
            self.assertEqual(relay["schematic_mos"], prior["fanout"][name]["transistor_count"]
                             - 14*relay["replacements"])
        self.assertEqual(self.saved["spines_route"]["data_gates"], self.saved["grouped_tile"]["data_gates"])
        self.assertEqual(self.saved["grouped_tile"]["counts"]["surf_tap"], 4*17)
