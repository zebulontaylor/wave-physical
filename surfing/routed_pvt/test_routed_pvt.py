"""Check fixed reads and regeneration evidence without a simulator or build tree."""

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.routed_pvt.run import BASE, CASES, HERE, MODELS, SHARED, archive, complete_overlap, nominal
from surfing.tile.measure import graph


def sample(case):
    return json.loads((HERE/f"{case}.json").read_bytes())


MISSING = {"folded_dot_ss": (11, 51), "folded_dot_duty": (13, 39)}


class RoutedPVT(unittest.TestCase):
    def test_route(self):
        for case, (corner, period, read, mv) in CASES.items():
            with self.subTest(case=case):
                guide = case.startswith("guide_")
                ref = nominal(case)
                if case.startswith("folded_dot_"):
                    route_file = "compact_route/folded/dot4_folded"
                    control, cards = "folded_dot_ff", 13134
                elif guide:
                    route_file = "compact_repairs/cut2_guide"
                    control, cards = "guide_ss", 50180
                else:
                    route_file = "compact_route/cut2_tx2"
                    control, cards = "ss", 50295
                route = json.loads((HERE.parent/f"{route_file}.json").read_bytes())
                row = sample(case)
                annotation = row["annotation"]
                model = archive(MODELS[corner])
                self.assertEqual(row["source"]["words"], ref["source"]["words"])
                self.assertEqual((row["source"]["period_ps"], row["fixed_read_ps"]), (period, read))
                self.assertEqual(row["data_offset_ps"], 70)
                if case == "guide_fast_clock":
                    self.assertEqual(row["row_shift_mv"], [25, 25])
                    self.assertEqual(row["spine_shift_mv"], {"nmos": -25, "pmos": 25})
                    self.assertEqual(row["verified_offsets"], 6288)
                else:
                    self.assertEqual(row["row_shift_mv"], [mv, -mv])
                    self.assertEqual(row["verified_offsets"], 6064 if mv else 0)
                    self.assertNotIn("spine_shift_mv", row)
                self.assertEqual(row["hardware"], sample(control)["hardware"])
                self.assertEqual(row["hardware"]["cards"], cards)
                hashes = dict(ref["includes_sha256"])
                hashes["models.spice"] = model["includes_sha256"]["models.spice"]
                self.assertEqual(row["includes_sha256"], hashes)
                for key in ("supply_v", "corner", "temperature_c", "step_ps"):
                    self.assertEqual(row[key], model[key])
                self.assertEqual(annotation["graph_sha256"], route["sha256"]["graph.json"])
                self.assertEqual(annotation["spef_sha256"], route["sha256"]["routed.spef"])
                self.assertEqual(annotation["cell_area_um2"], route["cell_area_um2"])
                self.assertTrue(annotation["coupled"])
                for key, value in ref["annotation"].items():
                    if key != "ideal_deck_sha256":
                        self.assertEqual(annotation[key], value)
                self.assertEqual(row["coverage"], ref["coverage"])

    def verify_read(self, row, center):
        src = row["source"]
        circuit = "dot4" if row["coverage"]["receivers"] == 10 else "tile"
        words = [graph.reference(circuit, word) for word in src["words"]]
        trials = {x["delay_ps"]:x for x in row["read_trials"]}
        self.assertIn(center, row["guarded_read_ps"])
        for delay in (center-20, center, center+20):
            trial = trials[delay]
            self.assertEqual(trial["bad_bits"], 0)
            windows = []
            for j, (word, q, observed) in enumerate(zip(
                    words, trial["windows"], trial["reads"], strict=True)):
                root = src["rise_ps"] + j*src["period_ps"]
                self.assertEqual(observed["time_ps"], root+delay)
                self.assertEqual(int(observed["high"], 16), word)
                self.assertEqual(int(observed["unknown"], 16), 0)
                self.assertEqual(q["word"], word)
                self.assertEqual(q["time_ps"], root+delay)
                windows.append([t-root for t in q["stable_ps"]])
            a = max(lo for lo, _ in windows)
            b = min(hi for _, hi in windows)
            self.assertIn([round(a,3), round(b,3)], row["common_q_bands_ps"])
            self.assertGreaterEqual(min(center-a,b-center), 20)

    def test_reads(self):
        for case, (corner, _, center, _) in CASES.items():
            with self.subTest(case=case):
                row = sample(case)
                if case in MISSING:
                    bad, _ = MISSING[case]
                    self.assertEqual(row["common_q_bands_ps"], [])
                    self.assertFalse(row["pass_after_centering"])
                    trials = {x["delay_ps"]:x["bad_bits"] for x in row["read_trials"]}
                    self.assertEqual([trials[center+k] for k in (-20,0,20)], [bad]*3)
                    continue
                if case == "ss":
                    trials = {x["delay_ps"]:x["bad_bits"] for x in row["read_trials"]}
                    self.assertEqual([trials[center+k] for k in (-20,0,20)], [1,0,0])
                    self.assertEqual(row["errors"], {"fixed_read":1})
                    self.assertEqual(row["centered_read_ps"], 6170)
                    self.assertTrue(row["pass_after_centering"])
                else:
                    self.verify_read(row, center)
                if corner in SHARED:
                    self.verify_read(row, SHARED[corner])
                if case == "guide_fast_clock":
                    self.verify_read(row, 1930)
                    self.assertNotIn(1940, row["guarded_read_ps"])
                    late = next(x for x in row["read_trials"] if x["delay_ps"] == 1960)
                    self.assertEqual(late["bad_bits"], 1)
                    self.assertEqual(int(late["reads"][2]["unknown"], 16), 1 << 30)
                if case in ("guide_split", "guide_reverse"):
                    for selected in (1930, 1940):
                        self.verify_read(row, selected)

    def test_endpoints(self):
        for case in CASES:
            with self.subTest(case=case):
                row = sample(case)
                self.assertEqual(complete_overlap(row), case not in MISSING)
                self.assertEqual(row["complete_overlap"], case not in MISSING)
                dots = 1 if case.startswith("folded_dot_") else 4
                if case in MISSING:
                    _, crossings = MISSING[case]
                    self.assertEqual(row["quality"]["receiver_inputs"]["observed_rises"], crossings)
                    self.assertEqual(row["first_failure"]["data"]["pin"], 216)
                    self.assertTrue(row["errors"]["receiver_missing"])
                    self.assertTrue(row["errors"]["overlap"])
                    self.assertEqual(row["source"].get("high_ps"),
                                     1350 if case == "folded_dot_duty" else None)
                else:
                    self.assertEqual(row["half_supply"]["ordered_driver_pulses"], 6*306*dots)
                self.assertFalse(row["timing"]["failures"])
                self.assertFalse(row["launch"]["failures"])
                self.assertEqual(row["launch"]["transmitters"], 32*dots)
                self.assertEqual(row["launch"]["changes"], 328 if dots == 4 else 78)
                if dots == 4:
                    self.assertEqual(row["shared_inputs"]["clock_sinks"], 8)
                self.assertGreater(min(row["launch"][key] for key in
                                       ("min_hold_ps","min_setup_ps")), 0)
                groups = dict(taps=12, timing=274, transmitters=64, gates=242,
                              logic_inputs=534, receiver_inputs=10)
                for name, count in groups.items():
                    n = count*dots
                    q = row["quality"][name]
                    self.assertEqual(q["groups"], n)
                    if case in MISSING and name in ("gates", "logic_inputs", "receiver_inputs"):
                        self.assertLess(q["observed_rises"], 6*n)
                        self.assertGreater(q["incomplete_groups"], 0)
                    else:
                        self.assertEqual(q["observed_rises"], 6*n)
                        self.assertEqual(q["incomplete_groups"], 0)
                        if case == "folded_dot_duty" and name == "timing":
                            self.assertLess(q["min_peak"]["volts"], .9*row["supply_v"])
                            self.assertEqual(row["errors"]["fast_runt"], 8)
                        else:
                            self.assertGreaterEqual(q["min_peak"]["volts"], .9*row["supply_v"])
                    self.assertLess(q["max_reset"]["volts"], .1*row["supply_v"])
                startup = row["startup"]
                self.assertLess(startup["initial_low_max_v"], .1*row["supply_v"])
                self.assertLess(startup["prelaunch_max_v"], .1*row["supply_v"])
                self.assertGreater(startup["initial_clear_min_v"], .9*row["supply_v"])
                self.assertLess(startup["clear_10_ps"], startup["first_receiver_50_ps"])
                if case == "ff_auto":
                    self.assertEqual(startup["messages"], ["Warning: Dynamic gmin stepping failed"])
                    self.assertEqual(row["errors"], {"solver_warning":1})
                else:
                    self.assertEqual(startup["messages"], [])
                failed = case in MISSING or case in ("ss","ff_auto")
                self.assertEqual(row["verdict"], "fail" if failed else "pass")

    def test_power_up(self):
        for case in ("ff", "guide_ff", "folded_dot_ff"):
            row = sample(case)
            status = row["startup"]
            self.assertEqual(status["from_power_on_verdict"], "fail")
            self.assertTrue(status["from_power_on_errors"])
            self.assertEqual(status["ramp_ps"], 900)
            self.assertEqual(status["reset_end_ps"], 1600)
            self.assertEqual(status["quiet_start_ps"], row["audit_start_ps"])
            self.assertEqual(row["audit_start_ps"], 1500)
            self.assertEqual(row["source"]["rise_ps"], 1700)
            self.assertGreater(row["raw_samples"], row["samples"])
            expected = {"ff": (58,44,4), "guide_ff": (61,36,4), "folded_dot_ff": (2,0,0)}
            self.assertEqual((status["drivers_above_half"], status["assists_above_half"],
                              status["rx_above_half"]), expected[case])
            self.assertLess(status["powerup_q_max_v"], .5*row["supply_v"])
            self.assertLess(status["quiet_max_v"], .1*row["supply_v"])
            self.assertGreater(status["clear_min_v"], .9*row["supply_v"])

    def test_shared_phases(self):
        def guarded_span(bands):
            return max(a for a,_ in bands)+20, min(b for _,b in bands)-20

        for pair, expected in ((("ff","guide_ff"), (1215.5,1259.5)),
                               (("ss","guide_ss"), (6123.641,6213.536))):
            self.assertEqual(guarded_span([sample(k)["common_q_bands_ps"][0] for k in pair]),
                             expected)
        cases = ("guide_split","guide_reverse","guide_fast_clock")
        bands = [sample(k)["common_q_bands_ps"][0] for k in cases]
        for name in ("guide640_coupled","guide640_heldout","guide640_complement"):
            bands.append(archive(name)["common_q_bands_ps"][0])
        self.assertEqual(guarded_span(bands), (1917.5,1932.5))

    def test_handoff_requires_all_inputs(self):
        data = archive(BASE)
        self.assertTrue(complete_overlap(data))
        tx = data["handoffs"][0]["tx"]
        tx["before_first_rx"] -= 1
        self.assertFalse(complete_overlap(data))
        tx["before_first_rx"] += 1
        data["handoffs"].pop()
        self.assertFalse(complete_overlap(data))

    def test_read_rejects_partial_words(self):
        row = sample("guide_split")
        center = row["fixed_read_ps"]
        trial = next(r for r in row["read_trials"] if r["delay_ps"] == center+20)
        trial["reads"][-1]["unknown"] = "0000000001"
        with self.assertRaises(AssertionError):
            self.verify_read(row, center)


if __name__ == "__main__":
    unittest.main()
