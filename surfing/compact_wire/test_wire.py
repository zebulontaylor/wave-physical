"""Offline checks for the launch schedule, reset checks and Q apertures."""

import json
from hashlib import sha256
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact.design import circuit, drive
from surfing.compact_wire.run import HERE, stimulus
from surfing.compact_wire.measure import common_reads, launch, report, tx_peaks, window
from surfing.tile.run import graph
from surfing.wires.build import connectivity


class CompactWireTest(unittest.TestCase):
    def test_settled_supply_window(self):
        t = [0, 20, 42, 45, 60]
        v = {"i(vdd)": [1, 2, 3, 4, 5], "clk": [0, 0, 0, .9, 1.8]}
        self.assertEqual(window(t, v, None), (t, v))
        for start in (21, 42):
            time, signals = window(t, v, start)
            self.assertEqual(time, [42, 45, 60])
            self.assertEqual(signals, {"i(vdd)": [3, 4, 5], "clk": [0, .9, 1.8]})
        for start in (-1, 46, 61):
            with self.assertRaises(ValueError):
                window(t, v, start)
        with self.assertRaises(ValueError):
            report({"source": {"rise_ps": 45}}, None, start_ps=45)
        with self.assertRaises(ValueError):
            report({}, None, prefix=True, start_ps=0)

    def test_sources_keep_connectivity(self):
        for name, bits in (("dot4", 32), ("tile", 64)):
            d = circuit("cut2", 480, name=name)
            self.assertEqual(stimulus(d, 6, 480, 70)["deck"], drive(d, 70)["deck"])
            q = stimulus(d, 4, 920, 70)
            self.assertEqual(q["deck"].count("\nVd"), bits+1)
            self.assertIn("Vd0 d0 0 PWL(0 0.0 1175p 0.0 1205p 1.8", q["deck"])
            self.assertEqual(q["source"]["stop_ps"], 5820)
            self.assertEqual(len(q["source"]["words"]), 4)
            self.assertEqual(connectivity(d["deck"]), connectivity(q["deck"]))
            with self.assertRaises(ValueError):
                stimulus(d, 7, 480, 70)

    def test_two_transmitters_share_one_source(self):
        d = circuit("cut2", 480, name="tile")
        groups = [[*group[:2]] for group in d["groups"]] + [group[2:] for group in d["groups"]]
        local = dict(d, groups=groups, tx_bits=list(range(64))*2)
        routed = stimulus(local, 6, 480, 70)
        self.assertEqual(routed["deck"], drive(d, 70)["deck"])
        self.assertEqual(routed["groups"], groups)
        with self.assertRaises(ValueError):
            stimulus(dict(local, tx_bits=[0]), 6, 480, 70)

    def test_carry_burst_preserves_wiring(self):
        d = circuit("cut2", 480, name="tile")
        q = stimulus(d, 6, 960, 70, carry_read=2130)
        self.assertEqual(q["carry_read_ps"], 2130)
        self.assertEqual(connectivity(d["deck"]), connectivity(q["deck"]))
        results = [(graph.reference("tile", w) >> 10) & 1023 for w in q["source"]["words"]]
        self.assertEqual(results, [0, 900, 511, 512, 511, 512])
        with self.assertRaises(ValueError):
            stimulus(d, 6, 960, 70, carry_read=2129)

    def test_bands_require_same_phase_for_both_words(self):
        times = list(range(14))
        s = {"q0":[0]*8+[1]*6, "q1":[1]*5+[.5]*4+[0]*5}
        def bands():
            return common_reads(times, s, ["q0", "q1"], [2,1], [0,6], 1)
        self.assertEqual(bands(), [(3,4)])
        s["q1"][9] = .5
        self.assertEqual(bands(), [])

    def test_tx_launch_must_be_held_and_reset(self):
        d = dict(supply_v=1, groups=[[0]], pins=dict(leaves=[["f0"]]),
                 roots=["clk"], annotation={},
                 source=dict(words=[0,1], period_ps=8))
        times = list(range(16))
        clock = [0,0,0,1,1,0,0,0]*2
        roots = [0,8]
        signals = dict(clk=clock, f0=clock, pin_xtx0_d=[0]*8+[1]*8,
                       n0=[0]*4+[.8]+[0]*8+[1]+[0]*2, t0=[0]*13+[1]+[0]*2)
        self.assertEqual(launch(d, times, signals, roots)["failures"], {})
        # A late false-rail glitch cannot hide a weak pulse on the first word.
        peak, other = tx_peaks(d, times, signals, roots)
        self.assertEqual((peak["below_90"], other["below_90"]), (1, 0))
        signals["pin_xtx0_d"] = [0]*12+[1]*4
        self.assertIn("pin_xtx0_d", launch(d, times, signals, roots)["failures"])


class WireEvidenceTest(unittest.TestCase):
    def result(self, stem):
        return json.loads((HERE/"evidence"/f"{stem}.json").read_text())

    def test_read_phase_does_not_hide_runt(self):
        nominal = self.result("nominal")
        control = self.result("short_rc")
        repair = self.result("repair")
        self.assertEqual(nominal["source"], control["source"])
        self.assertEqual(nominal["includes_sha256"], control["includes_sha256"])
        self.assertEqual(nominal["guarded_read_ps"], [1570])
        self.assertEqual(control["common_q_bands_ps"], [])
        self.assertEqual(control["annotation"]["spef_sha256"],
                         repair["annotation"]["spef_sha256"])
        self.assertEqual(repair["guarded_read_ps"], [2120])
        self.assertEqual(repair["half_supply"]["ordered_driver_pulses"], 4*1224)
        self.assertEqual(repair["errors"], dict(data_runt=1, sink_runt=2))
        self.assertEqual(repair["quality"]["transmitters"]["min_peak"]["pin"], "t249")
        self.assertEqual(repair["verdict"], "fail")

    def test_layout_variants(self):
        views = self.result("transmitters")
        self.assertFalse(views["tx2300_1150"]["original_lef"])
        self.assertTrue(views["tx1150_420"]["original_lef"])
        for key in ("tx1150_1150", "tx1200_420"):
            self.assertEqual(views[key]["sha256"]["fanout.lef"],
                             views["tx1150_420"]["sha256"]["fanout.lef"])
        for model in views.values():
            self.assertEqual(model["drc_errors"], 0)
            self.assertTrue(model["mos_graph_match"])
            self.assertTrue(model["gds_roundtrip_match"])

    def test_route_and_assist_cost(self):
        baseline = self.result("short_rc")["annotation"]
        heavy = self.result("heavy")["annotation"]
        assisted = self.result("assisted")["annotation"]
        for key in ("spef_sha256", "graph_sha256", "nets", "connected_pins", "external_ports",
                    "resistors", "ground_caps", "ground_ff", "instances", "cell_area_um2"):
            self.assertEqual(heavy[key], baseline[key])
            self.assertEqual(assisted[key], baseline[key])
        self.assertEqual(heavy["tx"], "tx1200_420")
        self.assertEqual(heavy["ladder"]["clk2_nm"], 1300)
        self.assertNotIn("extra_inverters", heavy)
        sizes = sorted(assisted["extra_inverters"].values())
        self.assertEqual(sizes, [115]*96 + [230]*4)
        self.assertAlmostEqual(assisted["extra_area_um2"], (96*1.84 + 4*2.30)*5.44)

    def test_six_word_timing(self):
        for case in ("heavy", "assisted"):
            with self.subTest(case=case):
                run = self.result(case)
                words = run["source"]["words"]
                self.assertEqual((len(words), len(set(words))), (6, 5))
                self.assertEqual(words[-2], words[-1])
                self.assertEqual(run["launch"]["failures"], {})
                self.assertGreater(run["launch"]["min_setup_ps"], 0)
                self.assertGreater(run["launch"]["min_hold_ps"], 0)
                period = run["source"]["period_ps"]
                self.assertNotIn(2*period, run["passing_q_delays_ps"])
                self.assertNotIn(3*period, run["passing_q_delays_ps"])
                self.assertTrue(run["guarded_read_ps"])
                for delay in run["guarded_read_ps"]:
                    for shift in (-20, 0, 20):
                        self.assertIn(delay+shift, run["passing_q_delays_ps"])

    def test_repeated_data_can_hide_missing_pulse(self):
        run = self.result("assisted")
        self.assertEqual(run["guarded_read_ps"], [2030])
        self.assertEqual(run["verdict"], "fail")
        self.assertEqual(run["half_supply"], {"wrong_pair": 1194})
        self.assertEqual(run["quality"]["receiver_inputs"]["observed_rises"], 239)
        self.assertGreater(run["quality"]["gates"]["max_reset"]["volts"], .18)
        self.assertEqual(run["audit_at_2t"]["first"]["receiver"]["pin"], 30)

    def test_complete_routed_tile(self):
        run = self.result("heavy")
        self.assertEqual(run["verdict"], "pass")
        self.assertEqual(run["errors"], {})
        self.assertEqual(run["half_supply"]["ordered_driver_pulses"], 6*1224)
        for span in run["half_supply"]["products"]:
            self.assertGreater(span["old_arithmetic_high"], 0)
            self.assertGreater(span["old_arithmetic_pending"], 0)
            self.assertLess(span["before_first_old_output_ps"], 0)
            self.assertGreater(span["before_last_old_output_ps"], 0)
        for group in run["quality"].values():
            self.assertEqual(group["observed_rises"], 6*group["groups"])
            self.assertEqual(group["incomplete_groups"], 0)
            self.assertGreater(group["min_peak"]["volts"], 1.62)
            self.assertLess(group["max_reset"]["volts"], .18)
        (a, b), = run["common_q_bands_ps"]
        self.assertIn(round((a+b)/20)*10, run["guarded_read_ps"])

    def test_overlap_at_physical_receivers(self):
        handoff = self.result("heavy_handoff")
        raw = (HERE/"evidence/heavy.json").read_bytes()
        self.assertEqual(handoff["summary_sha256"], sha256(raw).hexdigest())
        self.assertEqual(handoff["samples_sha256"], self.result("heavy")["samples_sha256"])
        self.assertEqual(len(handoff["adjacent"]), 5)
        for span in handoff["adjacent"]:
            self.assertLess(span["tx_before_first_rx_ps"], 0)
            self.assertGreater(span["launch_before_first_rx_ps"], 0)
            self.assertGreater(span["products_before_last_rx_ps"], 0)

    def test_split_output_loads(self):
        baseline = self.result("heavy")["annotation"]
        tx = self.result("transmitters")["tx1200_420"]
        split = self.result("split690")["annotation"]["split"]
        self.assertEqual(len(split["masks"]), 64)
        self.assertEqual(sum(v.bit_count() for v in split["masks"].values()), 140)
        self.assertEqual(len(split["models"]), 21)
        for mask in set(split["masks"].values()):
            view = split["models"][f"surf_tx4_{mask:02x}"]
            self.assertEqual(view["sha256"]["fanout.lef"], tx["sha256"]["fanout.lef"])
            self.assertEqual(view["drawn_fets"], 26+2*mask.bit_count())
            self.assertEqual(view["drc_errors"], 0)
            self.assertTrue(view["mos_graph_match"] and view["gds_roundtrip_match"])
        for name, rejects in (("split690", 22), ("split710", 30)):
            run = self.result(name)
            self.assertEqual(run["annotation"]["split"], split)
            self.assertEqual(run["annotation"]["spef_sha256"], baseline["spef_sha256"])
            self.assertEqual(run["errors"], {"fast_runt": rejects})
            self.assertTrue(run["guarded_read_ps"])

    def test_cut_timing(self):
        clock = self.result("clock_guard_700")
        self.assertEqual(len(clock["results"]), 71)
        for pin in clock["results"].values():
            self.assertEqual(len(pin["peak_v"]), 2)
            self.assertGreater(min(pin["peak_v"]), 1.62)

    def test_split700_requires_distinct_data(self):
        original, stress = self.result("split700"), self.result("carry700")
        self.assertEqual(original["annotation"]["split"], stress["annotation"]["split"])
        self.assertEqual(original["includes_sha256"], stress["includes_sha256"])
        self.assertEqual(original["verdict"], "pass")
        handoff = self.result("split700_handoff")
        self.assertEqual(handoff["samples_sha256"], original["samples_sha256"])
        self.assertGreater(min(span["tx_before_first_rx_ps"] for span in handoff["adjacent"]), 16)
        self.assertEqual(stress["errors"], dict(data_overlap=1, sink_overlap=2))
        self.assertEqual(stress["quality"]["gates"]["max_reset"]["pin"], "n1202")
        self.assertGreater(stress["quality"]["gates"]["max_reset"]["volts"], .4)
        both = self.result("common700")
        for name, digest in both["hashes"].items():
            self.assertEqual(sha256((HERE/"evidence"/f"{name}.json").read_bytes()).hexdigest(), digest)
        self.assertEqual(both["common_guarded_read_ps"], [2000])
        for checks in both["trials"].values():
            bits = {trial["delay_ps"]:trial["bad_bits"] for trial in checks}
            self.assertEqual([bits[t] for t in (1980, 2000, 2020)], [0, 0, 0])

    def test_reset_replay(self):
        data = self.result("reset")
        full = self.result("carry700")
        self.assertEqual(data["source_sha256"], full["samples_sha256"])
        trials = data["trials"]
        worst = full["quality"]["logic_inputs"]["max_reset"]["volts"]
        self.assertLess(abs(trials[0]["highest_trough"]["v"]-worst), .005)
        self.assertEqual([t["width_nm"] for t in trials if not t["errors"]], [600, 550])
        for trial in trials[1:]:
            self.assertTrue(trial["layout"]["original_lef"])
            self.assertEqual(trial["layout"]["drc_errors"], 0)
            self.assertGreater(trial["lowest_peak"]["v"], 1.62)

    def test_trimmed_tile(self):
        common = self.result("common_trim700")
        self.assertIn(2000, common["common_guarded_read_ps"])
        self.assertEqual(common["fixed_carry_read_ps"], 2000)
        layout = self.result("reset")["trials"][-1]["layout"]
        self.assertEqual(layout["width_nm"], 550)
        for name in ("trim700", "trimcarry700"):
            run = self.result(name)
            digest = sha256((HERE/"evidence"/f"{name}.json").read_bytes()).hexdigest()
            self.assertEqual(common["hashes"][name], digest)
            self.assertEqual(run["errors"], {})
            self.assertEqual(run["annotation"]["trim"]["layout"], layout)
            self.assertEqual(run["annotation"]["trim"]["targets"], common["changed_gates"][name])
            self.assertEqual(len(common["changed_gates"][name]), 8)
            self.assertEqual(run["half_supply"]["ordered_driver_pulses"], 6*1224)
            self.assertLess(common["buffer_1202"][name]["highest_trough"]["v"], .18)
            handoff = self.result(name+"_handoff")
            self.assertEqual(handoff["summary_sha256"], digest)
            self.assertEqual(len(handoff["adjacent"]), 5)
            for span in handoff["adjacent"]:
                self.assertGreater(span["tx_before_first_rx_ps"], 0)


if __name__ == "__main__":
    unittest.main()
