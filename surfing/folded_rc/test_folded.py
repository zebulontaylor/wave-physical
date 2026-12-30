"""Verify the folded-dot readout and its dependency on the chosen signal wires."""

from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.folded_rc.run import FAMILY, SURF, digest, projection, replace_words, shared
from surfing.tile.run import graph
from surfing.compact_rc.deck import source_circuit
from surfing.compact_rc.tile import assemble
from surfing.compact_wire.run import stimulus
from surfing.rc_crosscheck import challenge


def read(path):
    return json.loads(path.read_text())


class Folded(unittest.TestCase):
    def test_extra_launches_keep_clock_offset_and_drain(self):
        dot = source_circuit(dict(design="dot4", padfree=True), "tt")
        for base in (dot, assemble(dot, 480)):
            d = stimulus(base, 6, 680, 70)
            d["deck"] += f"\n.tran {d['step_ps']}p 6000p 0 {d['step_ps']}p\n"
            words = challenge.words() if base is dot else challenge.tile_words()
            trial = replace_words(d, words)
            self.assertEqual(trial["source"]["stop_ps"], 7360)
            self.assertIn("5015p", trial["deck"])
            self.assertEqual([graph.reference(d["name"], w) & 1023 for w in words],
                             [272, 511, 512, 220, 125, 512, 511, 200])
            self.assertEqual(replace_words(trial, d["source"]["words"])["deck"], d["deck"])
            with self.assertRaises(ValueError):
                replace_words(d, [0, 1 << (32 if base is dot else 64)])

    def test_area_basis(self):
        d = read(SURF/"padfree/evidence/routed_tt640.json")
        budget = projection(dict(d, name="dot4"))
        self.assertEqual(budget["boundary_um2"],
                         read(SURF/"registered_route/tile_reg.json")["boundary_area_um2"])
        self.assertAlmostEqual(budget["registered_tile_um2"], 56394.0864)
        self.assertAlmostEqual(budget["pipe8_budget_left_um2"], -1104.3404)

    def test_folded_arithmetic(self):
        reference = read(SURF/"autocell/tight.json")
        folded = read(FAMILY/"folded.json")
        self.assertEqual(reference["schematic_sha256"], folded["schematic_sha256"])
        for kind, base in reference["cells"].items():
            cell = folded["cells"][kind]
            for key in ("ports", "directions", "drawn_fets", "mos_graph_match",
                        "drc_errors", "gds_roundtrip_match"):
                self.assertEqual(cell[key], base[key])
        for part in ("folded.spice", "folded.lef"):
            self.assertEqual(digest(FAMILY/part), folded["sha256"][part])

    def test_preview(self):
        before = read(SURF/"padfree/evidence/routed_tt640.json")
        after = read(HERE/"evidence/preview_tt640.json")
        self.assertTrue(after["annotation"]["preview"])
        for key in ("source", "data_offset_ps", "ramp_ps", "step_ps", "coverage", "fixed_read_ps"):
            self.assertEqual(before[key], after[key])
        for key in ("spef_sha256", "graph_sha256", "instances", "cell_area_um2",
                    "ground_caps", "coupling_caps", "resistors"):
            self.assertEqual(before["annotation"][key], after["annotation"][key])
        includes = before["includes_sha256"].copy()
        del includes["tight.spice"]
        model = shared((FAMILY/"folded.spice").read_text())
        includes["folded.spice"] = sha256(model.encode()).hexdigest()
        self.assertEqual(includes, after["includes_sha256"])

    def test_new_wires(self):
        d = read(HERE/"evidence/routed_tt640.json")
        preview = read(HERE/"evidence/preview_tt640.json")
        a = d["annotation"]
        for key in ("source", "step_ps", "coverage", "fixed_read_ps", "includes_sha256"):
            self.assertEqual(d[key], preview[key])
        self.assertNotEqual(a["spef_sha256"], preview["annotation"]["spef_sha256"])
        self.assertEqual(a["cell_area_um2"], preview["annotation"]["projected_cell_area_um2"])
        self.assertEqual((a["resistors"], a["ground_caps"], a["coupling_caps"]), (2159, 2803, 7775))
        self.assertEqual((a["connected_pins"], a["external_ports"]), (2244, 44))
        self.assertEqual(d["verdict"], "pass")
        self.assertTrue(all(row["products_before_first_rx"] == 64 for row in d["handoffs"]))

    def test_measurements(self):
        for path in sorted((HERE/"evidence").glob("*.json")):
            with self.subTest(path=path):
                d = read(path)
                a = d["annotation"]
                self.assertEqual(a["folded_manifest_sha256"], digest(FAMILY/"folded.json"))
                self.assertTrue(a["coupled"])
                self.assertGreater(a["coupling_caps"], 0)
                copies = 4 if "shared_inputs" in d else 1
                name = "tile" if copies == 4 else "dot4"
                self.assertEqual(a["instances"], copies*387)
                if not a["preview"]:
                    physical = read(SURF/"compact_route/folded"/(a["route"]+".json"))
                    self.assertTrue(physical["routed"])
                    self.assertEqual(physical["router_violations"], 0)
                    self.assertEqual(physical["sink_pins"], copies*1529)
                    self.assertEqual(physical["physical_cells"], a["instances"])
                    self.assertEqual(physical["cell_area_um2"], a["cell_area_um2"])
                    self.assertEqual(physical["sha256"]["graph.json"], a["graph_sha256"])
                    self.assertEqual(physical["sha256"]["routed.spef"], a["spef_sha256"])
                self.assertEqual(d["area_projection"], projection(dict(d, name=name)))
                self.assertEqual(d["verdict"] == "pass", not d["errors"])
                if d["errors"]:
                    continue
                launches = len(d["source"]["words"])
                self.assertEqual(len(d["handoffs"]), launches-1)
                self.assertGreater(min(row["tx_lead_ps"] for row in d["handoffs"]), 0)
                self.assertGreater(min(d["old_arithmetic_during_tx"]), 0)
                center = d["fixed_read_ps"]
                self.assertIn(center, d["guarded_read_ps"])
                self.assertTrue(any(a <= center-20 and center+20 <= b
                                    for a, b in d["common_q_bands_ps"]))
                self.assertEqual([t["delay_ps"] for t in d["fixed_trials"]],
                                 [center-20, center, center+20])
                expected = [graph.reference(name, w) for w in d["source"]["words"]]
                if d["stress"]:
                    dots = [v >> 10 & 1023 for v in expected] if copies == 4 else expected
                    self.assertEqual(dots, [0, 900, 511, 512, 511, 512])
                for trial in d["fixed_trials"]:
                    self.assertNotIn("failure", trial)
                    self.assertEqual([int(t["high"], 16) for t in trial["reads"]], expected)
                    self.assertFalse(any(int(t["unknown"], 16) for t in trial["reads"]))
                self.assertFalse(d["launch"]["failures"])
                for k, n in dict(taps=12, timing=274, transmitters=64, gates=242,
                                 logic_inputs=534, receiver_inputs=10).items():
                    p = d["quality"][k]
                    self.assertEqual(p["observed_rises"], n*copies*launches)
                    self.assertEqual(p["incomplete_groups"], 0)
                    self.assertGreaterEqual(p["min_peak"]["volts"], .9*d["supply_v"])
                    self.assertLess(p["max_reset"]["volts"], .1*d["supply_v"])

    def test_readable_q_can_hide_weak_assist(self):
        fast = read(HERE/"evidence/preview_tt600.json")
        self.assertEqual(fast["errors"], {"fast_runt": 16})
        self.assertIn(1900, fast["guarded_read_ps"])
        self.assertTrue(all(not t["bad_bits"] for t in fast["fixed_trials"]))
        self.assertLess(fast["quality"]["timing"]["min_peak"]["volts"], .9*fast["supply_v"])

    def test_second_read_phase(self):
        for path in (HERE/"evidence").glob("*680.json"):
            d = read(path)
            with self.subTest(path=path):
                self.assertEqual(d["source"]["period_ps"], 680)
                fixed = 2000 if "shared_inputs" in d else 1960
                alt = 1960 if "shared_inputs" in d else 1950
                self.assertEqual((d["fixed_read_ps"], d["alternate_read_ps"]), (fixed, alt))
                q = d["per_bit_q_bands_ps"]
                self.assertEqual(len(q), d["coverage"]["receivers"])
                alternate = d["alternate_trials"]
                self.assertEqual([r["delay_ps"] for r in alternate], [alt-20, alt, alt+20])
                safe = all(r["bad_bits"] == 0 and not r["failure"] for r in alternate)
                fits = any(a <= alt-20 and b >= alt+20 for a, b in d["common_q_bands_ps"])
                self.assertEqual(d["alternate_guarded"], safe and fits)
                if safe and fits:
                    for runs in q.values():
                        self.assertTrue(any(a <= alt-20 and b >= alt+20 for a, b in runs))


if __name__ == "__main__":
    unittest.main()
