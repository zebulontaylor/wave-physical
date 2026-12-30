"""Offline checks for the compact adder cut and its evidence."""

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_rc.deck import HERE, STOP_PS, circuit, cone, connectivity, drive, layout, tune
from surfing.compact_rc.dot import shared_inputs, timing_quality
from surfing.compact_rc.holdout import ZERO_PRODUCTS, patterns_at_gates, qualified, replace_vectors
from surfing.compact_rc.loads import nominal
from surfing.compact_rc.measure import guards
from surfing.compact_rc.phase import slack
from surfing.compact_rc.tile import assemble
from surfing.compact_rc.witness import plot
from surfing.compact_wire.run import stimulus
from surfing.extracted.check import launch_pins
from surfing.tile.measure import expected
from surfing.tile.run import graph
from surfing.tile.trace import edges


def archived(name):
    return json.loads((HERE/f"evidence/{name}.json").read_text())


class CompactRC(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = drive(circuit("cut2", 480), 70)
        cls.g = connectivity(cls.d["deck"])

    def test_tree_charge_is_per_physical_net(self):
        wires, pads, paths = nominal(self.d["deck"], self.g)
        self.assertEqual(set(paths), {pin for net, pin in self.g["branches"].values()})
        self.assertAlmostEqual(wires["p0_0_b0"], 4*25*.148128)
        self.assertAlmostEqual(wires["p0_0_l0"], 4*10*.136233)
        self.assertEqual(pads["b0_0"], 8.5)
        self.assertEqual(wires["b0_0"], 1)
        self.assertEqual(wires["t27"], 1)
        self.assertEqual(wires["n596"], 1)
        self.assertEqual(wires["q0"], 0)

    def test_keep_every_tx_output_and_direct_sink(self):
        d = dict(self.d, annotation={"ideal":True})
        cut = layout(cone(d, self.g, [562, 563, 595, 596], STOP_PS), "strong")
        self.assertEqual((cut["active_cells"], cut["load_cells"]), (57, 127))
        cells = {row.split()[0].lower():row.split()[1:]
                 for row in cut["deck"].splitlines() if row.startswith("X")}
        active = [name for name, args in cells.items() if name.startswith("xtx") and args[0] != "0"]
        self.assertEqual(len(active), 12)
        for name in active:
            args = cells[name]
            self.assertEqual(args[-1], "surf_tx4")
            self.assertEqual(len(set(args[2:-2])), 8)
            for net in args[2:-2]:
                sinks = [k.split(":")[0] for k, role in self.g["nets"][net].items() if role=="input"]
                self.assertEqual(len(sinks), 2)
                for sink in sinks:
                    self.assertIn(net, cells[sink])
        self.assertEqual(sum(s.startswith("Cpad") for s in cut["deck"].splitlines()), 3)

    def test_held_input_checks_both_edges(self):
        t = list(range(12))
        pulse = [0, 0, 1, 1, 0, 0, 0, 0, 1, 1, 0, 0]
        for old, new in ((0, 1), (1, 0)):
            ok, = guards(t, [old]*6+[new]*6, pulse, [old,new], [0,6], 6, 1)
            self.assertGreater(min(ok), 0)
            bad, = guards(t, [old]*8+[new]*4, pulse, [old,new], [0,6], 6, 1)
            self.assertLess(bad[1], 0)

    def test_reference(self):
        ref = archived("ideal")
        self.assertEqual(ref["verdict"], "pass")
        self.assertEqual(ref["source"], self.d["source"])
        self.assertEqual(ref["checks"]["phase"]["events"], 58*6)
        self.assertEqual(ref["checks"]["timing"]["pins"], 22)
        self.assertEqual(ref["checks"]["hold"]["changes"], 28)
        self.assertEqual(ref["outputs"]["g562"]["bits"], [0,1,0,0,0,0])
        self.assertEqual(ref["outputs"]["g563"]["bits"], [0,1,0,1,1,1])
        self.assertEqual(ref["outputs"]["g595"]["bits"], [0,1,0,1,1,1])
        self.assertEqual(ref["outputs"]["g596"]["bits"], [0,1,0,0,0,0])

    def test_wires_match_the_nominal_cut(self):
        loads = archived("loads")
        self.assertEqual((loads["nets"], loads["pins"]), (2926, 6084))
        self.assertEqual(sum(b["nets"] for b in loads["banks"].values()), loads["nets"])
        self.assertEqual(sum(b["pins"] for b in loads["banks"].values()), loads["pins"])
        self.assertEqual(loads["banks"]["transmitter"]["pins"], 2*512)
        for key, refkey in (("rc", "ideal"), ("reset", "reset_control")):
            case, ctrl = archived(key), archived(refkey)
            for field in ("source", "data_offset_ps", "selection", "includes_sha256",
                          "active_cells", "load_cells", "step_ps", "supply_v"):
                self.assertEqual(case[field], ctrl[field])
            for field in ("graph_sha256", "spef_sha256"):
                self.assertEqual(case["annotation"][field], loads[field])
            self.assertEqual(case["checks"]["sinks"]["pairs"], 24)
        case = archived("rc")
        self.assertEqual([len(case["checks"][k]["failures"])
                          for k in ("drivers", "sinks", "timing")], [32, 13, 8])
        self.assertEqual(case["outputs"]["g596"]["observed_rises"], [0,0,0])
        self.assertLess(case["input_overlap_ps"]["g363"][0], 50)

    def test_peak_and_reset_are_independent(self):
        peak, reset = archived("heavy"), archived("heavy_clk")
        self.assertEqual(peak["checks"]["drivers"]["failures"], {"t249":"runt"})
        self.assertEqual(reset["checks"]["drivers"]["failures"], {"t249":"overlap"})
        self.assertLess(peak["data_extrema"]["lowest_peak"]["v"], 1.62)
        self.assertGreater(reset["data_extrema"]["highest_trough"]["v"], .18)
        for key, drivers, pins in (("reset", 58, 22), ("assisted", 58, 22),
                                  ("heavy960", 87, 33), ("heavyassist", 87, 33),
                                  ("heavy640", 87, 33)):
            case = archived(key)
            self.assertEqual(case["verdict"], "pass")
            self.assertTrue(all(not c["failures"] for c in case["checks"].values()))
            self.assertEqual(case["checks"]["phase"]["events"], 6*drivers)
            self.assertEqual(case["checks"]["timing"]["pins"], pins)
            self.assertGreater(case["data_extrema"]["lowest_peak"]["v"], 1.62)
            self.assertLess(case["data_extrema"]["highest_trough"]["v"], .18)
            for value in case["outputs"].values():
                self.assertEqual(value["observed_rises"], value["bits"])

    def test_ladder_only_changes_selected_masters(self):
        d = dict(self.d, annotation={"ideal":True})
        before = layout(cone(d, self.g, [562, 563, 595, 596], STOP_PS), "strong")
        after = tune(before, (50, 50, 70, 80, 95), clk2=130)
        self.assertNotIn("ladder", before["annotation"])
        self.assertIn("Xb1_clk2 b1_neg1 b1_clk2 vdd inv_130", after["deck"])
        self.assertIn("Xb1_neg1 b1_clk1 b1_neg1 vdd inv_050", after["deck"])
        def connections(deck):
            return [line.split()[:-1] for line in deck.splitlines() if line.startswith("X")]
        self.assertEqual(connections(before["deck"]), connections(after["deck"]))
        with self.assertRaises(ValueError):
            tune(before, (125,))

    def test_dot_detects_incomplete_timing_reset(self):
        d = dict(supply_v=1, source=dict(words=[0,1]),
                 pins=dict(leaves=[["f0"]], spines=[["b0_0"]]))
        times = list(range(9))
        values = dict(f0=[0,1,1,0,0,1,1,0,0], b0_0=[0,1,1,.2,.2,1,1,0,0])
        traces = {n:edges(times, v, .5) for n,v in values.items()}
        checked = timing_quality(d, times, values, traces)
        self.assertEqual(list(checked["failures"]), ["b0_0"])

    def test_dot_controls(self):
        result = archived("dot720_preview")
        self.assertEqual(result["verdict"], "pass")
        self.assertEqual(result["coverage"]["drivers"], 306)
        self.assertEqual(result["coverage"]["gate_input_pairs"], 534)
        self.assertEqual(result["coverage"]["assists"], 274)
        trial, = (t for t in result["read_trials"] if t["delay_ps"] == 1800)
        self.assertEqual(trial["bad_bits"], 0)
        self.assertEqual([int(t["high"], 16) for t in trial["reads"]], [0,900,123,552,471,471])
        overlap = result["half_supply"]["tx"]
        self.assertEqual(len(overlap), 5)
        self.assertGreaterEqual(min(row["old_arithmetic_high"] for row in overlap), 61)
        other = archived("dot640_preview")
        self.assertEqual(other["errors"], {"data_overlap":1})
        self.assertGreater(other["data_extrema"]["highest_trough"]["v"], .18)

    def test_stress_reaches_the_timing_and_logic_limits(self):
        good, bad = archived("stress720"), archived("stress640")
        self.assertEqual(good["selection"], bad["selection"])
        self.assertEqual(good["checks"]["phase"]["events"], 222)
        self.assertEqual(good["verdict"], "pass")
        self.assertEqual(bad["checks"]["drivers"]["failures"], {"t331":"runt"})
        self.assertEqual(set(bad["checks"]["timing"]["failures"]), {"f574","f575"})

    def test_coupling_capacitance_is_counted_once(self):
        for period in (640, 720):
            explicit = archived(f"dot{period}_coupled")
            grounded = archived(f"dot{period}_rc")
            c, g = explicit["annotation"], grounded["annotation"]
            self.assertEqual(explicit["includes_sha256"], grounded["includes_sha256"])
            self.assertEqual(explicit["source"], grounded["source"])
            self.assertEqual(c["spef_sha256"], g["spef_sha256"])
            self.assertEqual(c["resistors"], g["resistors"])
            self.assertEqual(c["coupling_caps"], 5889)
            self.assertEqual(g["coupling_caps"], 0)
            self.assertAlmostEqual(c["ground_ff"]+2*c["coupling_ff"], g["ground_ff"], places=4)

    def test_generated_controls_use_generated_devices(self):
        auto, tight = archived("auto720_seed"), archived("tight720_seed")
        self.assertEqual(auto["source"], tight["source"])
        for result, files in ((auto, {"auto.spice", "control.spice", "weak.spice"}),
                              (tight, {"tight.spice", "narrow.spice"})):
            self.assertEqual(result["verdict"], "pass")
            self.assertTrue(result["annotation"]["ideal"])
            self.assertEqual(result["annotation"]["generated_masters"], 387)
            self.assertEqual(set(result["includes_sha256"]), files | {"and.spice", "models.spice"})
            self.assertTrue(result["guarded_read_ps"])
            self.assertEqual(result["coverage"]["transmitters"], 32)
            self.assertEqual(result["annotation"]["ladder"]["widths_nm"], [550,550,800,950,1150])

    def test_generated_auto_route(self):
        ref, wires = archived("auto720_seed"), archived("auto_loads")
        for key in ("auto720_coupled", "auto640_coupled"):
            result = archived(key)
            ann = result["annotation"]
            self.assertEqual(result["includes_sha256"], ref["includes_sha256"])
            self.assertEqual(ann["generated_masters"], 387)
            self.assertTrue(ann["coupled"])
            self.assertEqual(ann["resistors"], 2141)
            self.assertEqual(ann["coupling_caps"], 6228)
            self.assertEqual(ann["spef_sha256"], wires["spef_sha256"])
            self.assertEqual(ann["graph_sha256"], wires["graph_sha256"])
        good = archived("auto720_coupled")
        self.assertEqual(good["verdict"], "pass")
        self.assertEqual(good["guarded_read_ps"], [1990])
        self.assertGreaterEqual(min(r["tx"]["lead_rx_ps"] for r in good["handoffs"]), 49)
        bad = archived("auto640_coupled")
        self.assertEqual(bad["errors"], {"data_overlap":1, "sink_overlap":2})
        self.assertEqual(bad["audit_at_2t"]["first"]["data"]["pin"], 302)

    def test_generated_tight_route(self):
        ref, wires = archived("tight720_seed"), archived("tight_loads")
        for key in ("tight720_coupled", "tight640_coupled"):
            result = archived(key)
            ann = result["annotation"]
            self.assertEqual(result["verdict"], "pass")
            self.assertEqual(result["includes_sha256"], ref["includes_sha256"])
            self.assertEqual(ann["generated_masters"], 387)
            self.assertTrue(ann["coupled"])
            self.assertEqual(ann["resistors"], 2163)
            self.assertEqual(ann["coupling_caps"], 6936)
            self.assertEqual(ann["spef_sha256"], wires["spef_sha256"])
            self.assertEqual(ann["graph_sha256"], wires["graph_sha256"])
        fast = archived("tight640_coupled")
        self.assertIn(3*fast["source"]["period_ps"], fast["guarded_read_ps"])
        for row in fast["handoffs"]:
            self.assertGreater(row["products"]["lead_rx_ps"], 26)
            self.assertEqual(row["products"]["before_first_rx"], 64)
            self.assertEqual(row["tx"]["before_first_rx"], 64)
        self.assertGreaterEqual(min(row["old_arithmetic_high"]
                                    for row in fast["half_supply"]["products"]), 47)
        for key, read in (("tight600_coupled", 1900), ("tight460_ff", 1250), ("tight2160_ss", 6070)):
            result = archived(key)
            self.assertEqual(result["verdict"], "pass")
            self.assertIn(read, result["guarded_read_ps"])
            for field in ("ladder", "graph_sha256", "spef_sha256", "generated_masters"):
                self.assertEqual(result["annotation"][field], fast["annotation"][field])
            for lib in ("tight.spice", "narrow.spice"):
                self.assertEqual(result["includes_sha256"][lib], fast["includes_sha256"][lib])

    def test_tile_q_can_pass_while_an_internal_rail_fails(self):
        result, wires = archived("tile640_coupled"), archived("tile_loads")
        self.assertEqual(result["annotation"]["spef_sha256"], wires["spef_sha256"])
        self.assertEqual((wires["nets"], wires["pins"]), (2946, 6228))
        self.assertEqual(result["errors"], {"data_overlap":1, "sink_overlap":2})
        self.assertEqual(result["quality"]["gates"]["max_reset"]["pin"], "n574")
        self.assertEqual(result["quality"]["logic_inputs"]["max_reset"]["pin"], "pin_xg613_cf")
        self.assertIn(1920, result["guarded_read_ps"])
        trial, = (r for r in result["read_trials"] if r["delay_ps"] == 1920)
        words = result["source"]["words"]
        self.assertEqual([int(r["high"],16) for r in trial["reads"]],
                         [graph.reference("tile", word) for word in words])
        self.assertEqual(result["shared_inputs"]["clock_sinks"], 8)
        self.assertEqual(2*result["shared_inputs"]["d_changes"], result["launch"]["changes"])
        self.assertEqual(result["annotation"]["generated_masters"], 1548)
        self.assertEqual(result["coverage"]["transmitters"], 128)
        self.assertEqual(result["half_supply"]["ordered_driver_pulses"], 7344)

    def test_full_tile_and_recovery_samples(self):
        good, bad = archived("tile680_coupled"), archived("tile640_coupled")
        self.assertEqual(good["verdict"], "pass")
        self.assertIn(1950, good["guarded_read_ps"])
        self.assertEqual(good["includes_sha256"], bad["includes_sha256"])
        self.assertEqual(good["source"]["words"], bad["source"]["words"])
        for key in ("spef_sha256", "graph_sha256", "ladder", "cell_area_um2"):
            self.assertEqual(good["annotation"][key], bad["annotation"][key])
        for row in good["handoffs"]:
            self.assertGreater(row["tx"]["lead_rx_ps"], 40)
            self.assertEqual(row["tx"]["before_first_rx"], 256)
            self.assertEqual(row["products"]["before_last_rx"], 256)
        for result in (good, bad):
            period = result["source"]["period_ps"]
            witness = archived(f"tile{period}_witness")
            self.assertEqual(result["samples_sha256"], witness["samples_sha256"])
            paired = [max(a,b) for t,a,b in witness["reset"]]
            self.assertEqual(min(paired), witness["trough_v"])
            self.assertEqual(sum(v < .18 for v in paired), 15 if result is good else 0)
            self.assertEqual(set(witness["early_q_above_10pct"]), {"q8","q18","q28","q38"})
        records = [archived(f"{case}_witness") for case in ("tile640", "tile680", "guide640")]
        self.assertEqual((HERE/"recovery.svg").read_text(), plot(records)+"\n")
        mid = archived("tile650_coupled")
        self.assertEqual(mid["annotation"]["spef_sha256"], good["annotation"]["spef_sha256"])
        self.assertEqual(mid["verdict"], "pass")
        self.assertIn(3*mid["source"]["period_ps"], mid["guarded_read_ps"])
        self.assertLess(mid["data_extrema"]["highest_trough"]["v"], .18)
        self.assertGreater(mid["data_extrema"]["highest_trough"]["v"], .17)

    def test_rerouting_restores_640_ps_with_the_same_circuit(self):
        base, good = archived("tile640_coupled"), archived("guide640_coupled")
        for key in ("includes_sha256", "source", "supply_v", "corner", "step_ps",
                    "data_offset_ps", "ramp_ps", "coverage"):
            self.assertEqual(base[key], good[key])
        before, after = base["annotation"], good["annotation"]
        for key in ("ideal_deck_sha256", "graph_sha256", "ladder", "generated_masters",
                    "cell_area_um2", "connected_pins", "coupled"):
            self.assertEqual(before[key], after[key])
        self.assertNotEqual(before["spef_sha256"], after["spef_sha256"])
        self.assertEqual(after["spef_sha256"], archived("guide_loads")["spef_sha256"])
        self.assertEqual((after["resistors"], after["coupling_caps"]), (8827, 28193))
        self.assertEqual(good["verdict"], "pass")
        self.assertIn(3*good["source"]["period_ps"], good["guarded_read_ps"])
        self.assertEqual(len(good["handoffs"]), 5)
        for row in good["handoffs"]:
            self.assertGreater(row["tx"]["lead_rx_ps"], 110)
            self.assertEqual(row["products"]["before_first_rx"], 256)
            self.assertGreater(row["products"]["lead_rx_ps"], 6)
        witness = archived("guide640_witness")
        self.assertEqual(good["samples_sha256"], witness["samples_sha256"])
        paired = [max(a,b) for t,a,b in witness["reset"]]
        self.assertEqual(min(paired), witness["trough_v"])
        self.assertLess(min(paired), .019)
        self.assertEqual(sum(v < .18 for v in paired), 25)
        self.assertEqual(set(witness["early_q_above_10pct"]), {"q8","q17","q28","q38"})

    def test_coupled_dot_handoffs_and_corner_hardware(self):
        base = archived("dot630_coupled")
        for key, delay in (("dot630_coupled", 1840), ("dot460_ff", 1200), ("dot2160_ss", 5870)):
            result = archived(key)
            self.assertEqual(result["verdict"], "pass")
            self.assertIn(delay, result["guarded_read_ps"])
            self.assertEqual(result["launch"]["changes"], 78)
            self.assertEqual(result["half_supply"]["ordered_driver_pulses"], 1836)
            shapes = {"timing":1644, "logic_inputs":3204, "receiver_inputs":60, "taps":72}
            for family, pulses in shapes.items():
                self.assertEqual(result["quality"][family]["observed_rises"], pulses)
            for field in ("graph_sha256", "spef_sha256", "ladder"):
                self.assertEqual(result["annotation"][field], base["annotation"][field])
            for lib in ("inset.spice", "support.spice", "fanout.spice", "weak.spice", "taper.spice"):
                self.assertEqual(result["includes_sha256"][lib], base["includes_sha256"][lib])
            self.assertEqual(len(result["handoffs"]), 5)
            for row in result["handoffs"]:
                self.assertEqual(row["tx"]["before_first_rx"], 64)
                self.assertEqual(row["products"]["before_last_rx"], 64)
                self.assertGreater(row["tx"]["lead_rx_ps"], 0)
                self.assertAlmostEqual(row["tx"]["lead_rx_ps"],
                                       row["old_rx_ps"][0]-row["tx"]["rise_ps"][1])
        self.assertEqual([r["products"]["before_first_rx"] for r in base["handoffs"]],
                         [63,64,64,63,64])
        failed = archived("dot620_coupled")
        self.assertEqual(failed["errors"], {"data_overlap":1, "sink_overlap":2})
        for name in ("dot620_coupled", "dot400_ff", "dot1900_ss"):
            failed = archived(name)
            self.assertEqual(failed["audit_at_2t"]["first"]["data"]["pin"], 167)
            self.assertGreater(failed["data_extrema"]["highest_trough"]["v"], .1*failed["supply_v"])
        self.assertLess(base["data_extrema"]["highest_trough"]["v"], .18)
        fine = archived("dot630_step2")
        self.assertEqual(fine["step_ps"], 2)
        self.assertEqual(fine["source"], base["source"])
        self.assertEqual(fine["annotation"], base["annotation"])
        self.assertEqual(fine["includes_sha256"], base["includes_sha256"])
        self.assertEqual(fine["verdict"], "pass")
        self.assertEqual(fine["guarded_read_ps"], base["guarded_read_ps"])

    def test_tile_uses_two_transmitters_per_operand_bit(self):
        d = assemble(circuit("cut2", 480, name="dot4"), 480)
        live = connectivity(d["deck"])
        self.assertEqual(len(d["instances"]), 1660)
        self.assertEqual(len(launch_pins(d)), 256)
        self.assertEqual(len(live["nets"]["clk"]), 1+8)
        self.assertEqual(len(live["nets"]["clear"]), 1+40)
        self.assertEqual(len(live["ports"]), 64+40+2)
        for bit in range(64):
            pins = {f"xtx{j}:d" for j, b in enumerate(d["tx_bits"]) if b == bit}
            self.assertEqual(len(pins), 2)
            self.assertEqual(set(live["nets"][f"d{bit}"]), pins | {f"d{bit}"})
        adjusted = stimulus(d, 6, 640, 70)
        self.assertEqual(adjusted["deck"].count("\nVd"), 65)
        self.assertEqual(connectivity(adjusted["deck"]), live)
        for word in d["source"]["words"]:
            gates = expected(d["graph"], word)
            actual = sum(gates[i] << j for j, i in enumerate(d["graph"]["outputs"]))
            self.assertEqual(actual, graph.reference("tile", word))

    def test_shared_input_skew_uses_both_receiving_pins(self):
        d = dict(tx_bits=list(range(64))*2, roots=[f"root{k}" for k in range(8)],
                 source=dict(words=[0, (1<<64)-1, 0], rise_ps=200, period_ps=640))
        traces = {name:dict(rise_ps=[t+k for t in (200, 840, 1480)])
                  for k, name in enumerate(d["roots"])}
        for j in range(128):
            traces[f"pin_xtx{j}_d"] = dict(rise_ps=[920+j//64], fall_ps=[1560+int(j==75)*4])
        result = shared_inputs(d, traces)
        self.assertEqual(result["clock_skew_ps"], [7, 7, 7])
        self.assertEqual(result["d_changes"], 128)
        self.assertEqual((result["d_max_skew_bit"], result["d_max_skew_ps"]), (11, 4))
        traces["pin_xtx75_d"]["fall_ps"].clear()
        self.assertIn("error", shared_inputs(d, traces))

    def test_heldout_changes_only_stimulus_and_duration(self):
        d = assemble(circuit("cut2", 480, name="dot4"), 480)
        d = stimulus(d, 6, 680, 70)
        stop = d["source"]["stop_ps"]
        d["deck"] = d["deck"].split(".control")[0] + f".tran 5p {stop}p 0 5p\n.end\n"
        d["annotation"] = dict(ideal_deck_sha256="original")
        short, full, more, extended = (replace_vectors(d, mode)
                                       for mode in ("heldout", "directed", "complement", "extended"))
        self.assertFalse(set(d["source"]["words"]) & set(short["source"]["words"]))
        self.assertEqual(short["source"]["words"], full["source"]["words"][5:11])
        self.assertEqual(len(full["source"]["words"]), 29)
        self.assertEqual(full["source"]["stop_ps"], stop + 23*680)
        self.assertEqual(short["source"]["stop_ps"], stop)
        words = full["source"]["words"]
        self.assertEqual(patterns_at_gates(d["graph"], words)["distinct"], 5064)
        complete = patterns_at_gates(d["graph"], words + more["source"]["words"])
        self.assertEqual(complete, dict(distinct=5136, possible=5136, complete_gates=968, gates=968))
        self.assertEqual(extended["source"]["words"][:7], more["source"]["words"])
        suffix = extended["source"]["words"][7:]
        self.assertFalse(set(suffix) & set(words))
        self.assertEqual(len(set(suffix)), 3)
        for word in suffix:
            self.assertEqual(graph.reference("tile", word), 0)
            self.assertEqual(expected(d["graph"], word)[331], 0)
        for design in (short, full, more, extended):
            self.assertEqual(connectivity(design["deck"]), connectivity(d["deck"]))
            self.assertEqual(design["deck"].count("\nVd"), 65)

    def check_fixed_capture(self, key, mode, center, count):
        base = archived(key+"_coupled")
        case = archived(key+"_"+mode)
        fixed = case["fixed_capture"]
        self.assertEqual(case["verdict"], "pass")
        self.assertEqual(fixed["reference"], key+"_coupled")
        self.assertTrue(fixed["inside"])
        self.assertEqual(fixed["center_ps"], center)
        self.assertIn(center, base["guarded_read_ps"])
        self.assertEqual(fixed["trials"], [dict(delay_ps=t, bad_bits=0)
                                          for t in (center-20, center, center+20)])
        self.assertEqual(fixed["bits_per_trial"], count*40)
        self.assertEqual(case["includes_sha256"], base["includes_sha256"])
        for field in ("ladder", "graph_sha256", "spef_sha256", "generated_masters"):
            self.assertEqual(case["annotation"][field], base["annotation"][field])
        self.assertEqual(case["source"]["period_ps"], base["source"]["period_ps"])
        self.assertEqual(case["data_offset_ps"], base["data_offset_ps"])
        self.assertEqual(len(case["source"]["words"]), count)
        if mode == "heldout":
            self.assertFalse(set(base["source"]["words"]) & set(case["source"]["words"]))
        self.assertEqual(case["half_supply"]["ordered_driver_pulses"], count*1224)
        for cls, pins in (("logic_inputs",2136), ("receiver_inputs",40), ("timing",1096), ("taps",48)):
            self.assertEqual(case["quality"][cls]["observed_rises"], count*pins)
        self.assertEqual(len(case["handoffs"]), count-1)
        return case

    def test_holdout_uses_the_original_read_center(self):
        base = self.check_fixed_capture("tile680", "heldout", 1950, 6)
        extra = self.check_fixed_capture("tile680", "complement", 1950, 7)
        more = self.check_fixed_capture("guide640", "complement", 1920, 7)
        self.assertEqual(extra["source"]["words"], more["source"]["words"])
        guided = self.check_fixed_capture("guide640", "heldout", 1920, 6)
        self.assertEqual(base["source"]["words"], guided["source"]["words"])
        for row in guided["handoffs"]:
            self.assertEqual(row["products"]["before_first_rx"], 256)

    def test_continuous_directed_and_complementary_coverage(self):
        full = self.check_fixed_capture("tile680", "directed", 1950, 29)
        guided = self.check_fixed_capture("guide640", "directed", 1920, 29)
        self.assertEqual(guided["source"]["words"], full["source"]["words"])
        self.assertEqual(sum(t["products"]["before_first_rx"] for t in guided["handoffs"]), 7168)
        d = assemble(circuit("cut2", 480, name="dot4"), 480)
        more = archived("tile680_complement")
        words = full["source"]["words"]
        self.assertEqual(full["vector_patterns"], patterns_at_gates(d["graph"], words))
        self.assertEqual(words[5:11], archived("tile680_heldout")["source"]["words"])
        coverage = patterns_at_gates(d["graph"], words+more["source"]["words"])
        self.assertEqual(coverage["complete_gates"], 968)
        self.assertEqual(sum(t["products"]["before_first_rx"] for t in full["handoffs"]), 6354)
        for handoff in full["handoffs"]:
            self.assertEqual(handoff["products"]["before_last_rx"], 256)
            self.assertGreater(handoff["tx"]["lead_rx_ps"], 40)

    def test_secondary_read_is_independent_of_primary_capture(self):
        cases = archived("guide640_phase")
        self.assertEqual([row["case"] for row in cases],
                         ["guide640_coupled", "guide640_heldout", "guide640_complement",
                          "guide640_directed"])
        for row in cases:
            result = archived(row["case"])
            self.assertEqual(row["original_errors"], result["errors"])
            self.assertEqual(row["samples_sha256"], result["samples_sha256"])
            self.assertEqual([probe["center_ps"] for probe in row["probes"]], [1920,1930,1940])
            for probe in row["probes"]:
                center = probe["center_ps"]
                margins = probe["guard_slack"]
                lo, hi = margins["band_ps"]
                self.assertIn([lo,hi], result["common_q_bands_ps"])
                self.assertAlmostEqual(margins["setup_ps"], center-20-lo)
                self.assertAlmostEqual(margins["hold_ps"], hi-center-20)
                self.assertEqual(probe["inside"], min(margins["setup_ps"], margins["hold_ps"]) >= 0)
                if center == 1920 and "fixed_capture" in result:
                    self.assertEqual(result["fixed_capture"],
                                     {k:v for k,v in probe.items() if k != "guard_slack"})

    def test_secondary_phase_must_match_recorded_samples(self):
        key = "guide640_coupled"
        case = archived(key)
        self.assertNotIn(1940, case["guarded_read_ps"])
        self.assertTrue(qualified(case, key, 1940))
        self.assertFalse(qualified(dict(case, samples_sha256="changed"), key, 1940))
        self.assertFalse(qualified(dict(case, verdict="fail"), key, 1940))
        self.assertFalse(qualified(case, key, 1960))

    def test_660_reuses_the_guided_hardware(self):
        case = archived("guide660_coupled")
        previous = archived("guide640_coupled")
        for key in ("includes_sha256", "step_ps", "data_offset_ps", "ramp_ps"):
            self.assertEqual(previous[key], case[key])
        for key in ("spef_sha256", "graph_sha256", "cell_area_um2", "ladder"):
            self.assertEqual(previous["annotation"][key], case["annotation"][key])
        self.assertEqual(case["verdict"], "pass")
        self.assertEqual(previous["source"]["words"], case["source"]["words"])
        self.assertEqual(sum(row["products"]["before_first_rx"] for row in case["handoffs"]),1258)
        self.assertGreater(min(row["tx"]["lead_rx_ps"] for row in case["handoffs"]),90)
        check = archived("guide660_phase")[0]
        self.assertEqual(check["samples_sha256"], case["samples_sha256"])
        for center in (1940,1950,1960):
            self.assertTrue(qualified(case, "guide660_coupled", center))

    def test_extended_repeats_zero_without_reset(self):
        case = self.check_fixed_capture("guide660", "extended", 1940, 10)
        expected = archived("guide640_complement")["source"]["words"]
        self.assertEqual(case["source"]["words"], expected + ZERO_PRODUCTS)
        segments = archived("segments")
        self.assertEqual([r["case"] for r in segments],
                         ["tile680_complement", "guide640_complement", "guide660_extended"])
        for record in segments:
            self.assertEqual(record["samples_sha256"], archived(record["case"])["samples_sha256"])
            self.assertEqual(record["first_seven"]["bits"], 280)
            self.assertTrue(all(t["bad_bits"] == 0 for t in record["first_seven"]["reads"]))
        end = segments[-1]
        self.assertEqual(end["last_three"]["bits"], 120)
        self.assertTrue(all(t["bad_bits"] == 0 for t in end["last_three"]["reads"]))
        for pair in end["recovery_331"][-2:]:
            self.assertEqual(pair["bits"], [0,0])
            self.assertLess(pair["min_joint_v"], .18)
            self.assertGreater(pair["below_10pct"], 0)
        self.assertGreater(end["recovery_331"][-2]["min_joint_v"], .16)
        check = archived("guide660_phase")[1]
        self.assertEqual(check["samples_sha256"], case["samples_sha256"])
        self.assertEqual([probe["center_ps"] for probe in check["probes"]], [1940,1950,1960])
        for probe in check["probes"]:
            self.assertTrue(probe["inside"])
            self.assertTrue(all(t["bad_bits"] == 0 for t in probe["trials"]))

    def test_read_guards_track_separate_limiting_bits(self):
        source = dict(words=[0], rise_ps=0, period_ps=640)
        result = dict(source=source, supply_v=1.8, common_q_bands_ps=[[15,50]])
        t = list(range(0, 101, 5))
        values = {f"q{i}":[0.0]*len(t) for i in range(40)}
        values["q18"] = [.2 if s < 15 else 0 for s in t]
        values["q30"] = [.2 if s > 50 else 0 for s in t]
        early = slack(result, t, values, 30)
        self.assertEqual(early["latest_valid"]["pin"], "q18")
        self.assertEqual(early["earliest_loss"]["pin"], "q30")
        self.assertEqual((early["setup_ps"], early["hold_ps"]), (-5,0))
        late = slack(result, t, values, 35)
        self.assertEqual((late["setup_ps"], late["hold_ps"]), (0,-5))
        self.assertIn("missed_center", slack(result, t, values, 60))


if __name__ == "__main__":
    unittest.main()
