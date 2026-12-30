"""Offline tests for SPEF attachment and pulse diagnostics."""

from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from surfing.extracted.check import launch_pins, logic, reads, tx_holds
from surfing.extracted.area import estimate
from surfing.extracted.cone import cone
from surfing.extracted.network import annotate, parallel_drivers, parse, pin_names, wires
from surfing.extracted.run import SURF, layout_models, tile, tune, widen_buffers
from surfing.tile.trace import edges
from surfing.wires import build, report


DECK = """Connected test
Vclk clk 0 0
Xb0_neg0 clk b0_neg0 vdd inv wn=.95
Cb0_neg0 b0_neg0 0 1f
Cwirep0_0_l0a b0_neg0 0 1.5f
Rp0_0_l0 b0_neg0 f0 3
Cwirep0_0_l0b f0 0 1.5f
Xp0_0_l0 f0 q0 vdd inv wn=2.4
Cpadp0_0 b0_neg0 0 4f
Cq0 q0 0 6f
.control
tran 1p 2n
.endc
.end
"""

SPEF = """*DESIGN_FLOW "PIN_CAP NONE"
*DELIMITER :
*C_UNIT 1 PF
*R_UNIT 1 OHM
*NAME_MAP
*1 clk
*2 b0_neg0
*3 xb0_neg0
*4 xp0_0_l0
*5 cpadp0_0
*6 q0
*D_NET *1 0.003
*CONN
*P clk I
*I *3:in I
*CAP
1 clk 0.002
2 *3:in *2:6 0.001
*RES
1 clk *3:in 5
*END
*D_NET *2 0.005
*CONN
*I *3:out O
*I *4:in I
*I *5:a I
*CAP
1 *3:out 0.004
2 *3:in *2:6 0.001
*RES
1 *3:out *2:6 10
2 *2:6 *4:in 11
3 *2:6 *5:a 12
*END
*D_NET *6 0.001
*CONN
*I *4:out O
*P q0 O
*CAP
1 q0 0.001
*RES
1 *4:out q0 2
*END
"""


class ExtractedTest(unittest.TestCase):
    def setUp(self):
        self.graph = build.connectivity(DECK)

    def test_pin_and_load_replacement(self):
        rc, sinks = report.extract(SPEF, self.graph["nets"])
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            data = {"graph.json": json.dumps(self.graph), "routed.spef": SPEF,
                    "cells.lef": "", "rc.json": json.dumps(rc), "sink_r.json": json.dumps(sinks)}
            for name, text in data.items():
                (path / name).write_text(text)
            digest = {name: sha256(text.encode()).hexdigest() for name, text in data.items()}
            (path/"results.json").write_text(json.dumps({"sha256": digest}))
            result = annotate(dict(deck=DECK), path)
            text = result["deck"]
            self.assertIn("Xb0_neg0 pin_xb0_neg0_in b0_neg0", text)
            self.assertIn("Xp0_0_l0 f0 pin_xp0_0_l0_out", text)
            self.assertIn("Rrc2 rc0 f0 11", text)
            self.assertIn("Cpadp0_0 pin_cpadp0_0_a 0 4f", text)
            self.assertIn("Cq0 q0 0 6f", text)
            for old in ("Cb0_", "Cwire", "Rp0_"):
                self.assertNotIn(old, text)
            self.assertEqual(result["annotation"]["ground_ff"], 9)
            self.assertEqual(result["annotation"]["resistors"], 5)
            with self.assertRaisesRegex(ValueError, "disagree"):
                annotate(dict(deck=DECK.replace(" f0 ", " f1 ")), path)
            (path / "routed.spef").write_text("")
            with self.assertRaisesRegex(ValueError, "stale"):
                annotate(dict(deck=DECK), path)

    def test_coupling_counted_once(self):
        lines, stats = wires(self.graph, SPEF, pin_names(self.graph), coupled=True)
        self.assertEqual(stats["coupling_ff"], 1)
        self.assertEqual(stats["ground_ff"], 7)
        self.assertEqual(stats["coupling_caps"], 1)
        self.assertIn("Crc0 rc0 pin_xb0_neg0_in 1f", lines)

    def test_reject_invalid_spef(self):
        for old, new in (("0.001", "0.0015"), ("*3:out O", "*3:out I"),
                         ("*2:6 10", "*2:6 0"), ("1 clk 0.002", "1 *1:9 0.002"),
                         ("*2:6 0.001", "*2:9 0.001")):
            with self.subTest(old=old), self.assertRaises(ValueError):
                parse(SPEF.replace(old, new, 1), self.graph["nets"])
        for token in ("PIN_CAP NONE", "*R_UNIT 1 OHM", "*C_UNIT 1 PF"):
            with self.subTest(token=token), self.assertRaises(ValueError):
                report.extract(SPEF.replace(token, ""), self.graph["nets"])

    def test_pulse_faults(self):
        time = list(range(8))
        for low, fault in (([0,0,0,0,0,1,1,0], None),
                           ([0,0,0,0,0,.7,.7,0], "runt"),
                           ([0,0,0,0,0,0,0,0], "missing"),
                           ([0,0,1,1,0,0,0,0], "overlap"),
                           ([0,0,0,0,0,0,1,1], "incomplete")):
            signals = {"t": [0,1,1,0,0,0,0,0], "n": low}
            traces = {k: edges(time, v, .5) for k,v in signals.items()}
            with self.subTest(fault=fault):
                self.assertEqual(logic(("t", "n"), [1,0], traces, signals, time, 1), fault)

    def test_q_requires_valid_voltage_on_both_sides(self):
        row, = reads([0,1,2], {"q0": [1,1,1], "q1": [0,.4,1]}, ["q0", "q1"], [1], [1], 1)
        self.assertEqual(row["high"], "0x1")
        self.assertEqual(row["unknown"], "0x2")
        self.assertEqual(row["bad_bits"], 1)

    def test_data_must_hold_until_launch_returns_low(self):
        time = list(range(10))
        launch = {"rise_ps": [1.5, 6.5], "fall_ps": [3.5, 8.5]}
        data = [0]*5 + [1]*5
        self.assertIsNone(tx_holds(time, data, launch, [0, 1], 1))
        data[8] = .75
        self.assertEqual(tx_holds(time, data, launch, [0, 1], 1), 1)

    def test_cone_retains_clock_and_load_cells(self):
        d = tile.design("dot4", words=[0, 0xffffffff], wn=.95)
        d["annotation"] = {"ideal": True}
        routing = build.connectivity(d["deck"])
        target = next(n for n in d["graph"]["nodes"] if n["op"] == "sand")
        cut = cone(d, routing, [target["id"]], 2550)
        self.assertLess(cut["active_cells"] + cut["load_cells"], len(routing["cells"]))
        self.assertIn("1215.0p 1.8 1685.0p 1.8 1715.0p 0)", cut["deck"])
        self.assertIn(f"Xg{target['id']} ", cut["deck"])
        self.assertIn(".tran 5p 2550p 0 5p", cut["deck"])
        with self.assertRaisesRegex(ValueError, "grounded"):
            cone(dict(d, annotation={"coupled": True}), routing, [target["id"]], 2550)

    def test_taper_only_changes_first_two_pairs(self):
        d = tile.design("tile", wn=.95)
        changed = tune(dict(d, annotation={}), None, taper=True)
        self.assertEqual(changed["annotation"]["tapered_inverters"], 16)
        self.assertEqual(changed["deck"].replace(" inv wn=0.8", " inv wn=0.95"), d["deck"])
        self.assertIn("Xb2_neg2 b2_clk2 b2_neg2 vdd inv wn=0.95", changed["deck"])
        self.assertIn("Xb2_0 clk b2_neg1 b2_0 vdd surf_tap wn=2.4", changed["deck"])

    def test_parallel_plan_uses_routed_multiplicity(self):
        d = tile.design("dot4")
        graph = build.connectivity(d["deck"])
        graph["physical_kinds"] = {k: v[0] for k, v in graph["cells"].items()}
        graph["boost"] = {"b0_0": 3, "p0_0_l0": 2}
        with self.assertRaisesRegex(ValueError, "abstracts"):
            parallel_drivers(graph)
        graph["physical_kinds"].update(xb0_0="surf_tap_3x", xp0_0_l0="tree_inv_2x")
        d["annotation"] = {"routed_boost": parallel_drivers(graph)}
        with self.assertRaisesRegex(ValueError, "boost"):
            tune(d, None)
        result = tune(d, None, boost=True)
        self.assertEqual(result["deck"].count("Xcopy"), 3)
        self.assertEqual(result["annotation"]["parallel_gains"], graph["boost"])
        self.assertNotIn("added_timing_area_um2", result["annotation"])

    def test_raised_reset_and_ladder_variants(self):
        d = tile.design("dot4", wn=.95)
        d["annotation"] = {"routed_boost": {"b0_1": 2}}
        graph = {name + "_sha256": sha256((SURF/"layout"/file).read_bytes()).hexdigest()
                 for name, file in (("layout", "raised.lef"), ("straps", "boost.lef"),
                                    ("support", "support.lef"))}
        layout_models(d, graph, "all")
        w = widen_buffers(d, xor=True)
        self.assertEqual(w["deck"].count(" wsbuf\n"), d["deck"].count(" sbuf\n"))
        self.assertIn('.include "wsbuf_raised.spice"', w["deck"])
        self.assertIn(".subckt wsbuf", w["cell_files"]["wsbuf_raised.spice"])
        self.assertIn(".subckt wsxor", w["cell_files"]["wsxor_raised.spice"])
        self.assertEqual(w["deck"].count(" wsxor\n"), w["annotation"]["wide_xors"])
        t = tune(w, None, boost=True, taper=True, drive=True, stretch=True)
        self.assertIn("Xb0_neg1 b0_clk1 b0_neg1 vdd inv_080", t["deck"])
        self.assertIn("Xb0_neg2 b0_clk2 b0_neg2 vdd inv_130", t["deck"])
        self.assertIn(".subckt inv_130", t["cell_files"]["drive.spice"])
        self.assertIn("Xb0_1 b0_clk1 xb0_1_end b0_1 vdd surf_tap_240_2x", t["deck"])
        self.assertIn("xdelay1_xb0_1 b0_neg3 xb0_1_mid vdd inv_070", t["deck"])
        self.assertNotIn("xdelay1_xb0_0", t["deck"])
        self.assertNotIn("xparallel", t["deck"])
        alt = tune(w, None, boost=True, double=True, stretch=True,
                   stretch_tx=True, taper=True, front=.7)
        self.assertIn("xdelay1_xb0_0 b0_neg1 xb0_0_mid vdd inv_070", alt["deck"])
        self.assertIn("Xb0_neg1 b0_clk1 b0_neg1 vdd inv_070", alt["deck"])
        self.assertEqual(alt["deck"].count("xparallel"), alt["annotation"]["double_spine"]["copies"])
        with self.assertRaisesRegex(ValueError, "one method"):
            tune(w, None, boost=True, double=True, drive=True)

    def test_track_access_and_strapped_device_models(self):
        d = tile.design("dot4", wn=.95)
        d["annotation"] = {"routed_boost": {"b0_0": 3, "p0_0_l0": 2}}
        graph = {name + "_sha256": sha256((SURF/"layout"/file).read_bytes()).hexdigest()
                 for name, file in (("layout", "tracks.lef"), ("straps", "boost.lef"),
                                    ("support", "support.lef"))}
        layout_models(d, graph, "all")
        trial = tune(d, None, boost=True, taper=True)
        self.assertIn("tracks.spice", trial["annotation"]["layout_models"])
        self.assertIn("vdd surf_tap_240_3x", trial["deck"])
        self.assertIn("vdd inv_240_2x", trial["deck"])
        self.assertIn("Xb0_neg0 clk b0_neg0 vdd inv_080", trial["deck"])
        self.assertNotIn("Xcopy", trial["deck"])
        self.assertIn(".subckt surf_tap_240_3x", trial["cell_files"]["boost.spice"])

    def test_fanout_inputs_share_launch_and_data_ports(self):
        import optimized
        for name, variant, pairs in (("dot4", "fanout", 2), ("tile", "fanout", 4),
                                     ("tile", "fused", 4)):
            graph = optimized.build(name, variant)
            d = tile.design(name, graph_obj=graph, by_output=True, wn=.95)
            d["annotation"] = {}
            mapping = launch_pins(d)
            self.assertEqual(len(mapping), len(d["groups"])*pairs)
            for bit, group in enumerate(d["groups"]):
                self.assertEqual([x for x in mapping if x[0] in group],
                                 [(i, f"f{group[0]}", f"pin_xtx{bit}_d") for i in group])
            files = {"layout": "tracks.lef", "support": "support.lef", "alternate": "alternate.lef"}
            hashes = {k + "_sha256": sha256((SURF/"layout"/v).read_bytes()).hexdigest()
                      for k,v in files.items()}
            layout_models(d, hashes, "all")
            self.assertEqual(d["libs"], [])
            self.assertIn(f".subckt surf_tx{pairs}", d["cell_files"]["fanout.spice"])
            self.assertEqual("parity.spice" in d["cell_files"], variant == "fused")

    def test_stored_cones(self):
        root = Path(__file__).resolve().parent / "evidence"
        ideal, rc, resized = [json.loads((root / f"{case}.json").read_text())
                              for case in ("ideal", "rc", "resized")]
        for row in (ideal, rc, resized):
            self.assertEqual((row["active_cells"], row["load_cells"]), (54, 119))
            self.assertEqual(row["source"], ideal["source"])
            self.assertEqual(len(row["peak_v"]), 28)
            self.assertEqual(row["supply_v"], 1.8)
            for cell, stamp in ideal["includes_sha256"].items():
                self.assertEqual(row["includes_sha256"][cell], stamp)
            for pin, pulse in row["outputs"].items():
                self.assertEqual([row["peak_v"][pin]], pulse["peak_v"])
                self.assertLess(pulse["rise_ps"][0], pulse["fall_ps"][0])
            self.assertGreater(min(row["peak_v"].values()), .5*row["supply_v"])
        self.assertEqual(rc["annotation"]["spef_sha256"], resized["annotation"]["spef_sha256"])
        weak = {pin for pin, v in rc["peak_v"].items() if v < 1.62}
        self.assertEqual(weak, {"n74", "t74", "n80", "t80", "n483"})
        for row in (ideal, resized):
            self.assertGreater(min(row["peak_v"].values()), 1.62)
            self.assertGreater(row["outputs"]["n483"]["overlap_ps"],
                               rc["outputs"]["n483"]["overlap_ps"])

    def test_sized_cells_on_fixed_spines(self):
        root = Path(__file__).resolve().parent / "evidence"
        base, layout = [json.loads((root / f"{case}.json").read_text())
                        for case in ("spines", "spines_layout")]
        for name in ("spef_sha256", "graph_sha256", "parallel_gains", "tapered_inverters"):
            self.assertEqual(base["annotation"][name], layout["annotation"][name])
        self.assertEqual(layout["annotation"]["drive_cells"], "extracted")
        for row in (base, layout):
            self.assertEqual(len(row["peak_v"]), 26)
            self.assertEqual(min(row["peak_v"], key=row["peak_v"].get), "n272")
            self.assertGreater(min(row["peak_v"].values()), .9*row["supply_v"])
            self.assertEqual(set(row["outputs"]), {"n465", "t465", "n593", "t593"})
            for item in row["outputs"].values():
                self.assertGreater(item["overlap_ps"], 0)

    def test_buffer_reset_restores_overlap(self):
        root = Path(__file__).resolve().parent / "evidence"
        original, wide = [json.loads((root / f"{case}.json").read_text())
                          for case in ("tx_focus", "tx_wide")]
        for key in ("source", "active_cells", "load_cells", "step_ps", "supply_v"):
            self.assertEqual(original[key], wide[key])
        for key, value in original["annotation"].items():
            self.assertEqual(wide["annotation"][key], value)
        self.assertEqual(wide["annotation"]["wide_sha256"], sha256(
            (SURF/"cells/width/width.spice").read_bytes()).hexdigest())
        self.assertEqual(set(original["checks"]["drivers"]["failures"]), {"t648", "t652", "t653"})
        self.assertFalse(original["outputs"]["n652"]["rise_ps"])
        self.assertEqual(wide["checks"]["drivers"], {"pairs": 38, "failures": {}})
        self.assertEqual(wide["checks"]["sinks"], {"pairs": 37, "failures": {}})
        self.assertLess(wide["peak_v"]["t872"], .1*wide["supply_v"])
        for pin, trace in wide["outputs"].items():
            self.assertGreater(trace["overlap_ps"], original["outputs"][pin]["overlap_ps"]+40)
            self.assertGreater(trace["max_v"], .9*wide["supply_v"])

    def test_timing_pulse_extension(self):
        root = Path(__file__).resolve().parent / "evidence"
        original, stretched = [json.loads((root / f"{case}.json").read_text())
                               for case in ("local_probe", "local_stretch")]
        for key in ("source", "active_cells", "load_cells", "step_ps", "supply_v", "includes_sha256"):
            self.assertEqual(original[key], stretched[key])
        for key in ("graph_sha256", "spef_sha256", "drive_sha256", "parallel_gains"):
            self.assertEqual(original["annotation"][key], stretched["annotation"][key])
        timing = original["checks"]["timing"]
        self.assertEqual(set(timing["failures"]), {"f0", "f9", "f11", "f128"})
        self.assertEqual(stretched["checks"]["timing"]["pins"], 39)
        for item in stretched["checks"].values():
            self.assertFalse(item["failures"])
        for pin in timing["failures"]:
            self.assertGreater(min(stretched["checks"]["timing"]["peak_v"][pin]), 1.62)

    def test_complete_tile_failure(self):
        root = Path(__file__).resolve().parent / "evidence"
        full = json.loads((root/"spines_sized_tt.json").read_text())
        self.assertEqual(full["verdict"], "fail")
        self.assertEqual([s["bad_bits"] for s in full["reads"]], [0, 5, 8])
        self.assertEqual(sum(s["pairs"] for s in full["levels"]), 2000)
        self.assertEqual(sum(s.get("sink_pairs", 0) for s in full["levels"]), 3104)
        self.assertEqual(sum(s.get("bad_fast", 0) for s in full["levels"]), 0)
        terms = json.loads((root/"first_products.json").read_text())
        self.assertEqual(terms, dict(full["first_products"], deck_sha256=full["deck_sha256"],
                                    spef_sha256=full["annotation"]["spef_sha256"]))
        self.assertEqual(set(terms["weak_tx"]), {"n48", "n49", "n59"})
        self.assertEqual(len(terms["weak"]), 8)
        self.assertEqual(sum(not t["output"]["rise_ps"] for t in terms["weak"].values()), 6)
        self.assertEqual(full["first_levels"][-1]["data"]["pin"], "n652")
        fault = full["read_fault"]
        self.assertEqual((fault["launch"], fault["bit"], fault["gate"]), (1, 8, 1960))
        pins = fault["pins"]
        early = pins["pin_xg1960_af"]["fall_ps"][0]
        self.assertAlmostEqual(early-pins["pin_xg1960_bt"]["rise_ps"][0], 35.690)
        self.assertLess(early, pins["f1960"]["rise_ps"][0])
        self.assertLess(pins["t1960"]["maximum_v"], .9)

    def test_drawn_gate_repair(self):
        root = Path(__file__).resolve().parent / "evidence"
        original, changed = [json.loads((root / f"{case}.json").read_text())
                             for case in ("raised_drawn", "raised_repair")]
        for key in ("source", "active_cells", "load_cells", "step_ps", "supply_v"):
            self.assertEqual(original[key], changed[key])
        for key in ("graph_sha256", "spef_sha256", "routed_boost", "routed_tx", "layout_models"):
            self.assertEqual(original["annotation"][key], changed["annotation"][key])
        applied = original["annotation"]["parallel_gains"]
        self.assertEqual(applied, changed["annotation"]["parallel_gains"])
        self.assertEqual(len(applied), 16)
        self.assertLess(applied.items(), original["annotation"]["routed_boost"].items())
        self.assertEqual(len(original["annotation"]["routed_tx"]), 7)
        self.assertEqual(len(changed["annotation"]["extra_tx"]), 13)
        for family, count in (("timing", 4), ("drivers", 7), ("sinks", 5)):
            self.assertEqual(len(original["checks"][family]["failures"]), count)
            self.assertFalse(changed["checks"][family]["failures"])
        for pin in ("t511", "n511", "t591", "n591"):
            self.assertGreater(original["outputs"][pin]["overlap_ps"], 180)
            self.assertLess(original["peak_v"][pin], 1.62)
            self.assertGreater(changed["peak_v"][pin], 1.8)

    def test_interrupted_candidate_is_not_a_storage_check(self):
        root = Path(__file__).resolve().parent / "evidence"
        partial = json.loads((root/"raised_partial.json").read_text())
        self.assertEqual(partial["verdict"], "incomplete")
        self.assertEqual(partial["reads"], [])
        self.assertLess(partial["last_ps"], min(partial["scheduled_reads_ps"]))
        self.assertTrue(0 < partial["ignored_tail_bytes"] < 8*partial["columns"])
        self.assertEqual(sum(x["pairs"] for x in partial["levels"][:5]), 960)
        for row in partial["levels"][:5]:
            self.assertEqual(row["data"]["reached_90pct"], row["pairs"])
        self.assertEqual(partial["levels"][3]["data"]["pin"], "n640")
        routed = json.loads((SURF/"wires/full_raised.json").read_text())
        self.assertEqual(estimate(routed, partial), json.loads((root/"raised_area.json").read_text()))


if __name__ == "__main__":
    unittest.main()
