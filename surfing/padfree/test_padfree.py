"""Check the unloaded dot, its four-way replication and the fixed read criteria."""

from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.compact_rc.deck import source_circuit
from surfing.compact_rc.tile import assemble
from surfing.padfree.route import remove_pads
from surfing.padfree.run import qualify, unload
from surfing.tile.run import graph
from surfing.wires.build import connectivity


def read(name):
    return json.loads((HERE / "evidence" / (name+".json")).read_text())


class PadFree(unittest.TestCase):
    def test_only_intentional_capacitors_removed(self):
        for corner in ("tt", "ff", "ss"):
            padded = source_circuit(dict(design="dot4"), corner)
            bare = source_circuit(dict(design="dot4", padfree=True), corner)
            for copies, old, new in ((1, padded, bare),
                                     (4, assemble(padded, 480), assemble(bare, 480))):
                self.assertEqual(new["deck"], remove_pads(old["deck"]))
                self.assertEqual(old["deck"].count("Cpad"), 28*copies)
                self.assertEqual(new["deck"].count("Cq"), 10*copies)
                self.assertNotIn("Cpad", new["deck"])
                before = connectivity(old["deck"])
                after = connectivity(new["deck"])
                self.assertEqual(after["branches"], before["branches"])
                self.assertEqual(after["ports"], before["ports"])
                self.assertEqual(len(after["cells"]), 387*copies)
                self.assertEqual(after["cells"], {k: v for k, v in before["cells"].items()
                                                  if not k.startswith("cpad")})
                self.assertEqual(sum(len(v)-1 for v in after["nets"].values()), 1529*copies)

    def test_reject_missing_pad_and_crossed_stub(self):
        names = [f"cpadp0_{i}" for i in range(28)]
        lines = [f"C{name[1:]} pin_{name}_a 0 1f\n" for name in names]
        deck = "".join(lines) + "Cq0 q0 0 6f\nCrc4 pin_cpadp0_0_a f44 0.2f\n"
        d = dict(deck=deck, generated=dict(masters=dict.fromkeys(names, "pad1")),
                 annotation=dict(profile="tight", coupled=True, generated_masters=387, instances=415))
        self.assertEqual(unload(d, True)["deck"], deck.split(lines[-1])[1])
        with self.assertRaises(ValueError):
            unload(d, False)
        for text in (deck.removeprefix(lines[0]), deck + lines[0],
                     deck.replace("pin_cpadp0_0_a", "pin_cpadp0_1_a")):
            with self.assertRaises(ValueError):
                unload(dict(d, deck=text), True)

    def test_overlap_and_fixed_guard_are_mandatory(self):
        base = dict(handoffs=[dict(tx=dict(lead_rx_ps=1))], source=dict(words=[0, 1]),
                    half_supply=dict(tx=[dict(old_arithmetic_high=1)]),
                    errors={}, verdict="pass", fixed_read_ps=1920, guarded_read_ps=[1920])
        qualify(base)
        self.assertEqual(base["verdict"], "pass")
        for key, value in (("handoffs", [dict(tx=dict(lead_rx_ps=0))]),
                           ("handoffs", dict(unordered=["t4", "n4"])),
                           ("half_supply", dict(tx=[dict(old_arithmetic_high=0)])),
                           ("guarded_read_ps", [1900]), ("errors", {"data_overlap": 1})):
            trial = deepcopy(base)
            trial[key] = value
            qualify(trial)
            self.assertEqual(trial["verdict"], "fail")

    def test_reference_and_unloaded_deck_match(self):
        for name, reference, center in (("tt640", "tight640_coupled", 1920),
                                        ("ff460", "tight460_ff", 1250),
                                        ("ss2160", "tight2160_ss", 6070)):
            sample = read("stubs_"+name)
            control = json.loads((HERE.parent / f"compact_rc/evidence/{reference}.json").read_text())
            for k in ("source", "step_ps", "corner", "supply_v", "temperature_c", "coverage",
                      "ramp_ps", "data_offset_ps", "includes_sha256"):
                self.assertEqual(sample[k], control[k])
            for k, value in control["annotation"].items():
                self.assertEqual(sample["annotation"][k], value)
            self.assertEqual(sample["annotation"]["padded_deck_sha256"], control["deck_sha256"])
            self.assertEqual(sample["annotation"]["unloaded_pad_proxies"], 28)
            self.assertEqual(sample["annotation"]["removed_ff"], 500.53574)
            self.assertEqual(sample["fixed_read_ps"], center)
            self.assertEqual(sample["verdict"], "pass")
            self.assertTrue(all(row["products_before_last_rx"] == 64 for row in sample["handoffs"]))
        handoffs = read("stubs_tt640")["handoffs"]
        self.assertTrue(all(row["products_before_first_rx"] == 64 for row in handoffs))

    def test_padless_route(self):
        audit = json.loads((HERE / "dot4_padfree.json").read_text())
        assembly = json.loads((HERE.parent / "assembly/padfree.json").read_text())
        self.assertEqual(assembly["sha256"]["routed.def"], audit["sha256"]["routed.def"])
        self.assertEqual(assembly["capacitor_proxies"]["count"], 0)
        before = read("stubs_tt640")
        after = read("routed_tt640")
        self.assertEqual(after["verdict"], "pass")
        for key in ("source", "includes_sha256", "coverage", "fixed_read_ps"):
            self.assertEqual(before[key], after[key])
        self.assertTrue(audit["routed"])
        self.assertFalse(audit["router_violations"])
        self.assertEqual(audit["seed_spef_sha256"], before["annotation"]["spef_sha256"])
        self.assertEqual(audit["sha256"]["routed.spef"], after["annotation"]["spef_sha256"])
        self.assertEqual(audit["sha256"]["graph.json"], after["annotation"]["graph_sha256"])
        self.assertEqual((audit["routed_nets"], audit["sink_pins"]), (754, 1529))
        self.assertEqual((audit["physical_cells"], after["annotation"]["instances"]), (387, 387))
        self.assertEqual(after["annotation"]["unloaded_pad_proxies"], 0)
        self.assertNotIn("pad", audit["occupied_um2"])
        self.assertAlmostEqual(before["annotation"]["cell_area_um2"]-audit["cell_area_um2"], 362.848)
        self.assertEqual(sum(h["products_before_first_rx"] for h in after["handoffs"]), 319)
        self.assertTrue(all(h["products_before_last_rx"] == 64 for h in after["handoffs"]))

    def test_unloaded_tile_uses_original_guide_wires(self):
        sample = read("guide_tt640")
        control = json.loads((HERE.parent / "compact_rc/evidence/guide640_coupled.json").read_text())
        for key, value in control["annotation"].items():
            self.assertEqual(sample["annotation"][key], value)
        self.assertEqual(sample["annotation"]["padded_deck_sha256"], control["deck_sha256"])
        self.assertEqual(sample["annotation"]["unloaded_pad_proxies"], 112)
        self.assertEqual(sample["annotation"]["removed_ff"], 2002.14296)
        self.assertEqual(sample["includes_sha256"], control["includes_sha256"])
        self.assertEqual(sample["source"], control["source"])
        self.assertEqual(sample["coverage"], control["coverage"])
        self.assertEqual(sample["fixed_read_ps"], 1920)
        self.assertEqual(sample["verdict"], "pass")
        self.assertEqual(sample["shared_inputs"]["clock_sinks"], 8)
        self.assertEqual(sum(h["products_before_first_rx"] for h in sample["handoffs"]), 1241)
        self.assertTrue(all(h["products_before_last_rx"] == 256 for h in sample["handoffs"]))

    def test_routed_600_guard_depends_on_phase(self):
        d = read("routed_tt600")
        control = json.loads((HERE.parent / "compact_rc/evidence/tight600_coupled.json").read_text())
        self.assertEqual(d["source"], control["source"])
        self.assertEqual(d["includes_sha256"], control["includes_sha256"])
        self.assertEqual(d["annotation"]["spef_sha256"], read("routed_tt640")["annotation"]["spef_sha256"])
        self.assertEqual(d["verdict"], "pass")
        self.assertEqual(d["fixed_read_ps"], 1900)
        self.assertNotIn(1800, d["guarded_read_ps"])
        self.assertEqual([row["bad_bits"] for row in d["three_period_trials"]], [1, 0, 0])
        self.assertTrue(all(h["products_before_first_rx"] == 64 for h in d["handoffs"]))

    def test_routed_620_meets_both_overlap_and_three_period_guard(self):
        d = read("routed_tt620")
        ref = read("routed_tt640")
        self.assertEqual(d["annotation"]["spef_sha256"], ref["annotation"]["spef_sha256"])
        self.assertEqual(d["source"]["words"], ref["source"]["words"])
        self.assertEqual(d["includes_sha256"], ref["includes_sha256"])
        self.assertEqual(d["verdict"], "pass")
        self.assertEqual(d["fixed_read_ps"], 3*d["source"]["period_ps"])
        self.assertGreater(min(d["old_arithmetic_during_products"]), 0)
        self.assertTrue(all(h["products_before_first_rx"] == 64 for h in d["handoffs"]))
        self.assertGreater(min(h["product_lead_ps"] for h in d["handoffs"]), 2*d["step_ps"])

    def test_measured_coverage(self):
        for path in sorted((HERE / "evidence").glob("*.json")):
            d = read(path.stem)
            with self.subTest(case=path.stem):
                self.assertEqual(d["verdict"] == "pass", not d["errors"])
                if d["errors"]:
                    continue
                self.assertTrue(d["annotation"]["coupled"])
                self.assertEqual(len(d["handoffs"]), 5)
                self.assertGreater(min(h["tx_lead_ps"] for h in d["handoffs"]), 0)
                self.assertGreater(min(d["old_arithmetic_during_tx"]), 0)
                center = d["fixed_read_ps"]
                self.assertIn(center, d["guarded_read_ps"])
                self.assertEqual([r["delay_ps"] for r in d["fixed_trials"]],
                                 [center-20, center, center+20])
                name = "tile" if "shared_inputs" in d else "dot4"
                expected = [hex(graph.reference(name, w)) for w in d["source"]["words"]]
                for r in d["fixed_trials"]:
                    self.assertNotIn("failure", r)
                    self.assertEqual(len(r["reads"]), 6)
                    self.assertEqual([t["high"] for t in r["reads"]], expected)
                    self.assertTrue(all(t["unknown"] == "0x0" for t in r["reads"]))
                for family in d["quality"].values():
                    self.assertEqual(family["observed_rises"], 6*family["groups"])
                    self.assertEqual(family["incomplete_groups"], 0)
                    self.assertGreaterEqual(family["min_peak"]["volts"], .9*d["supply_v"])
                    self.assertLess(family["max_reset"]["volts"], .1*d["supply_v"])


if __name__ == "__main__":
    unittest.main()
