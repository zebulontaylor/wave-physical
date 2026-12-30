"""Check the physical aliases, logic instances and pulse source in each deck."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.optimized.archive import verify_saved
from surfing.optimized.rates import CENTERED, READS, read_points
from surfing.optimized.run import HERE, VARIANTS, circuit
from surfing.tile.measure import expected
from graph import reference


class DeckTests(unittest.TestCase):
    def test_pins_and_receivers(self):
        for variant in VARIANTS:
            for name in ("dot4", "tile"):
                with self.subTest(variant=variant, name=name):
                    d = circuit(name, variant)
                    graph = d["graph"]
                    count = 64 if name == "tile" else 32
                    self.assertEqual(len(d["pins"]["leaves"][0]), count)
                    self.assertEqual(len(d["groups"]), count)
                    lines = d["deck"].splitlines()
                    cells = [row.split() for row in lines if row.startswith("Xg")]
                    self.assertEqual(Counter(c[-1] for c in cells),
                                     Counter(n["op"] for n in graph["nodes"]))
                    tx = [row.split() for row in lines if row.startswith("Xtx")]
                    self.assertEqual(len(tx), count)
                    for j, pins in enumerate(d["groups"]):
                        rails = [f"{pol}{i}" for i in pins for pol in "tn"]
                        suffix = str(len(pins)) if len(pins) > 1 else ""
                        self.assertEqual(tx[j], [f"Xtx{j}", f"d{j}", f"f{pins[0]}", *rails,
                                                 "vdd", "surf_tx" + suffix])
                    for word in d["source"]["words"]:
                        vals = expected(graph, word)
                        out = sum(vals[i] << k for k, i in enumerate(graph["outputs"]))
                        self.assertEqual(out, reference(name, word))

    def test_taper(self):
        d = circuit("dot4", taper=True, period=760)
        self.assertIn("Xb0_neg0 clk b0_neg0 vdd inv wn=0.8", d["deck"])
        self.assertIn("Xb0_neg2 b0_clk2 b0_neg2 vdd inv wn=0.95", d["deck"])
        self.assertEqual(d["source"]["period_ps"], 760)

    def test_keeper_replaces_only_the_parity_circuit(self):
        d = circuit("dot4", keeper=True)
        original = circuit("dot4")
        self.assertEqual(d["graph"], original["graph"])
        self.assertEqual(d["deck"].replace("keeper.spice", "parity.spice"), original["deck"])
        with self.assertRaisesRegex(ValueError, "fused"):
            circuit("dot4", "fanout", keeper=True)

    def test_saved_decks(self):
        for path in [*HERE.glob("*.json"), *HERE.glob("rates/fanout_*.json")]:
            with self.subTest(path=path):
                verify_saved(path)

    def test_tile_area_matches_measured_circuit(self):
        area = HERE.parent / "area" / "fanout.json"
        layout = json.loads(area.read_text())["fanout"]["tile"]
        assessments = json.loads((HERE / "rates/nominal.json").read_text())
        for corner, period in (("tt", 800), ("ff", 550), ("ss", 2450)):
            path = HERE / f"fanout_{corner}_tile_taper_wn1.15_{period}ps.json"
            with self.subTest(path=path):
                r = json.loads(path.read_text())
                key = f"{corner}_{period}ps"
                deck = layout["connected_decks_sha256"][key]
                self.assertEqual(layout["graph_sha256"], r["graph_sha256"])
                self.assertEqual(deck, r["deck_sha256"])
                self.assertEqual(r["samples_sha256"], assessments[corner]["samples_sha256"])
                self.check_assessment(r, assessments[corner])

    def check_assessment(self, r, assessment):
        self.assertEqual((assessment["gates"], assessment["products"]), (1524, 256))
        self.assertEqual(len(assessment["boundaries"]), 5)
        cells = HERE.parent / "fitted" / (r["timing"]["corner"] + ".json")
        self.assertEqual(assessment["fitted_sha256"], sha256(cells.read_bytes()).hexdigest())
        for key, margin in assessment["minima"].items():
            if key == "fitted_recovery" and r["source"]["period_ps"] == 400:
                self.assertLess(margin["ps"], 0)
            else:
                self.assertGreater(margin["ps"], 0, key)
        for launch, (tx, products) in enumerate(zip(r["overlap"], assessment["boundaries"], strict=True)):
            self.assertGreater(tx["before_first_old_output_ps"], 0)
            self.assertGreater(tx["old_arithmetic_pending"], 0)
            self.assertGreater(tx["old_arithmetic_high"], 0)
            self.assertGreater(products["old_arithmetic_pending"], 0)
            witness = products["witness"]
            low, high = products["product_span_ps"]
            self.assertLess(witness["rise_ps"], low)
            self.assertGreater(witness["fall_ps"], high)
            lead = round(r["result_rises_ps"][launch][0] - high, 3)
            self.assertEqual(products["before_first_old_output_ps"], lead)

    def test_matched_replays(self):
        for (corner, period), (cycles, shift) in READS.items():
            path = HERE / "rates" / f"{corner}{period}"
            result = json.loads((path / "replay.json").read_text())
            primary = result["random_and_directed"]
            self.assertEqual((primary["capture_cycles"], primary["capture_shift_ps"]), (cycles, shift))
            for key, name in (("timing_file_sha256", "timing.json"), ("tx_file_sha256", "tx4.json")):
                self.assertEqual(primary[key], sha256((path / name).read_bytes()).hexdigest())
            self.assertEqual(primary["period_ps"], period)
            self.assertEqual(primary["tx_period_ps"], period)
            for row, count in ((primary, 10240), (result["adjacent_pairs"], 324)):
                self.assertEqual(row["bit_checks"], 40*count)
                if (corner, period, count) == ("tt", 450, 10240):
                    self.assertFalse(row["passed"])
                    self.assertEqual(row["errors"]["recovery"], 64)
                    self.assertEqual(row["good"], 10179)
                    self.assertLess(row["margins_ps"]["recovery"], 0)
                else:
                    self.assertTrue(row["passed"])
                    self.assertEqual(row["good"], count)
                    self.assertGreater(min(row["margins_ps"].values()), 0)
                self.assertEqual(row["outside_table"], 0)
                self.assertEqual(row["expected_sha256"], row["observed_sha256"])
            self.assertEqual(result["coverage"]["incomplete_cells"], 0)
            for row in result["other_reads"]:
                if row["capture_shift_ps"] == 0:
                    self.assertFalse(row["passed"])
                    self.assertLess(row["margins_ps"]["setup"], 0)
                else:
                    self.assertEqual(row["capture_shift_ps"], period//2)
                    self.assertTrue(row["passed"] and row["adjacent_pairs"]["passed"])

    def test_source_clearance(self):
        rows = json.loads((HERE / "rates/launch_window.json").read_text())
        self.assertEqual([r["period_ps"] for r in rows], [520, 480, 460, 450, 430, 420, 400, 360])
        for row in rows:
            p = row["period_ps"]
            event = row["earliest"]
            left = round(event["input_mid_ps"] - event["tap_fall_ps"], 3)
            self.assertEqual(left, row["input_clearance_ps"][0])
            self.assertEqual(round(left - 15, 3), row["slew_start_clearance_ps"])
            self.assertEqual("rejection" in row, p <= 430)
            self.assertEqual(row["invalid_rails"] > 0, p == 360)
            if p >= 450:
                tx = json.loads((HERE / f"rates/tt{p}/tx4.json").read_text())["cases"][0]
                self.assertEqual(tx["deck_sha256"], row["deck_sha256"])
                self.assertGreater(row["first_and_recovery_ps"], 0)
        self.assertLess(min(rows[-1]["example"]["peak_v"]), .9*1.8)

    def test_full_tile_input_windows(self):
        rows = json.loads((HERE / "rates/input_margins.json").read_text())
        self.assertEqual(len(rows), 9)
        for row in rows:
            corner, period = row["corner"], row["period_ps"]
            trace = HERE / "traces" / f"fanout_{corner}_tile_taper_wn1.15_{period}ps.json"
            self.assertEqual(row["samples_sha256"], json.loads(trace.read_text())["samples_sha256"])
            self.assertEqual(row["data_center_ps"], -(period//5))
            low, half = row["tx_10pct"], row["tx_50pct"]
            for limits in (low, half):
                self.assertEqual(limits["changed_bits"], 164)
                self.assertGreater(limits["ramp_end_to_rise"]["ps"], 0)
            self.assertEqual(low["fall_to_next_ramp"]["ps"] < 0, corner == "tt" and period < 520)
            self.assertEqual(half["fall_to_next_ramp"]["ps"] < 0, corner == "tt" and period == 450)

    def test_higher_rates(self):
        for path in HERE.glob("rates/fanout_*_tile_taper_wn1.15_*.json"):
            r = json.loads(path.read_text())
            corner, period = r["timing"]["corner"], r["source"]["period_ps"]
            if "data_offset_ps" in r:
                offset, cycles, shift = CENTERED[period]
                self.assertEqual(r["data_offset_ps"], offset)
                words = r["source"]["words"]
                changes = sum((a ^ b).bit_count() for a, b in zip(words, words[1:]))
                for key in ("tx_10pct", "tx_50pct"):
                    guards = r["input_margins"][key]
                    self.assertEqual(guards["changed_bits"], changes)
                    self.assertGreater(guards["ramp_end_to_rise"]["ps"], 0)
                    self.assertGreater(guards["fall_to_next_ramp"]["ps"], 0)
            else:
                cycles, shift = READS[corner, period]
            self.assertEqual((r["capture_cycles"], r["capture_shift_ps"]), (cycles, shift))
            self.check_assessment(r, r["assessment"])
            expected = [row["word"] for row in r["q"]]
            points = [(t["cycles"], t["shift_ps"]) for t in r["read_trials"]]
            self.assertEqual(points, read_points(cycles, shift, period))
            for trial in r["read_trials"]:
                read = trial["cycles"]*period + trial["shift_ps"]
                self.assertEqual(trial["passed"], read >= cycles*period + shift)
                if trial["passed"]:
                    samples = trial.get("q", r["q"])
                    self.assertEqual([s["word"] for s in samples], expected)
                    self.assertEqual([s["time_ps"] for s in samples], [t + read for t in r["root_ps"]])
                else:
                    samples = trial["samples"]
                    self.assertEqual([s["expected"] for s in samples], expected)
                    self.assertTrue(any(s["wrong_mask"] or s["unsettled_mask"] for s in samples))
            if "three_words" in r:
                self.assertEqual(set(r["tx_timing"]), {f"f{i}" for i in range(0, 256, 4)})
                self.assertEqual(len(r["three_words"]), 4)
                for j, frame in enumerate(r["three_words"], 2):
                    self.assertEqual(frame["input_span_ps"], r["tx_rises_ps"][j])
                    first, last = frame["input_span_ps"]
                    for i, old in zip((j-2, j-1), frame["older"], strict=True):
                        self.assertEqual(old["launch"], i)
                        lead = round(r["result_rises_ps"][i][0] - last, 3)
                        self.assertEqual(lead, old["before_first_old_output_ps"])
                        self.assertGreater(lead, 0)
                        self.assertGreater(old["old_arithmetic_pending"], 0)
                        self.assertLess(old["witness"]["rise_ps"], first)
                        self.assertGreater(old["witness"]["fall_ps"], last)

    def test_three_words(self):
        centered = HERE / "rates/tt460_d41"
        summary = json.loads((centered / "replay.json").read_bytes())
        r = json.loads((HERE / "rates/fanout_tt_tile_taper_wn1.15_460ps_d41.json").read_bytes())
        self.assertEqual(summary["samples_sha256"], r["samples_sha256"])
        self.assertEqual(summary["leaves_sha256"], sha256((centered / "leaves.json").read_bytes()).hexdigest())
        for name, count in (("random_and_directed", 10240), ("adjacent_pairs", 324)):
            stream = summary[name]
            self.assertTrue(stream["passed"])
            self.assertEqual(stream["good"], count)
            self.assertEqual(stream["lead_2"]["positive"], count-2)
            self.assertGreater(stream["lead_2"]["minimum_ps"], 0)
            self.assertGreater(stream["margins_ps"]["recovery"], 0)

    def test_buffer_recovery(self):
        probe = json.loads((HERE / "recovery/results.json").read_bytes())
        for row in probe["recorded_pins"]:
            suffix = "460ps_d41" if row["period_ps"] == 460 else "450ps"
            trace = HERE / "rates" / f"fanout_tt_tile_taper_wn1.15_{suffix}.json"
            self.assertEqual(json.loads(trace.read_bytes())["samples_sha256"], row["source_sha256"])
            self.assertTrue(row["valid_pulses"])
            for pin in row["agreement"].values():
                self.assertLess(pin["max_crossing_error_ps"], 1)
        for sample in probe["fitted_inputs"]:
            interval = sample["intervals"][2]
            self.assertEqual(sample["period_ps"] == 450, interval["guard_margin_ps"] < 0)
            self.assertGreater(interval["ready_to_trigger_ps"], 0)
            next_delay = sample["intervals"][3]["delay_ps"]
            gap = (interval["fall_to_low_ps"] + interval["low_to_ready_ps"]
                   + interval["ready_to_trigger_ps"] + next_delay)
            self.assertAlmostEqual(gap, interval["gap_ps"], delta=.003)
        controls = {r["earlier_ps"]: r for r in probe["compressed"]}
        self.assertGreater(controls[60]["target"]["ready_to_trigger_ps"], 0)
        self.assertIsNone(controls[80]["target"]["ready_to_trigger_ps"])
        self.assertTrue(controls[130]["valid_pulses"])

    def test_centered_recovery_control(self):
        path = HERE / "rates/tt400_d70/replay.json"
        replay = json.loads(path.read_bytes())
        for key, clean in (("random_and_directed", 64), ("adjacent_pairs", 11)):
            row = replay[key]
            self.assertFalse(row["passed"])
            self.assertEqual(row["good"], clean)
            self.assertEqual({k for k, v in row["errors"].items() if v}, {"recovery"})
            self.assertEqual(row["expected_sha256"], row["observed_sha256"])

    def test_directed_recovery(self):
        from surfing.optimized.recovery.cone import audit
        from surfing.optimized.stress import INDICES, circuit as directed
        source = HERE / "rates/fanout_tt_tile_taper_wn1.15_400ps_d70_stress.json"
        run = json.loads(source.read_bytes())
        self.assertEqual(run["directed_indices"], list(INDICES))
        self.assertEqual(run["source"], directed()["source"])
        self.assertEqual(run["input_margins"]["tx_10pct"]["changed_bits"], 195)
        self.assertEqual(run["assessment"]["minima"]["fitted_recovery"]["gate"], 1710)
        probes = (HERE / "recovery/cones.json").read_bytes()
        rows = json.loads(probes)
        audit(rows)
        self.assertEqual([r["full_table_misses"] for r in rows], [26, 34])
        self.assertEqual(sum(r["crossings"] for r in rows), 1820)
        for row in rows:
            self.assertEqual(row["intervals"], 365)
            self.assertLess(row["worst_crossing"]["error_ps"], 1.2)
            self.assertEqual(row["incomplete"], [])
            self.assertGreater(row["minimum_ready_window"]["ready_window_ps"], 0)
            self.assertEqual(row["minimum_observed_spare"]["gate"], 1664)
        event = rows[1]["minimum_observed_spare"]
        self.assertEqual((event["pattern"], event["next_pattern"]), ("010", "000"))
        self.assertAlmostEqual(event["ready_to_trigger_ps"], 8.769)
        self.assertGreater(event["gap_ps"], 20*event["ready_to_trigger_ps"])

        replay = (HERE / "rates/tt400_d70/replay.json").read_bytes()
        stats = json.loads((HERE / "recovery/screening.json").read_bytes())
        self.assertEqual(stats["cones_sha256"], sha256(probes).hexdigest())
        self.assertEqual(stats["replay_sha256"], sha256(replay).hexdigest())
        warnings = json.loads(replay)["random_and_directed"]["errors"]["recovery"]
        for name, count in (("same_gate", 942599), ("same_neighbors", 596370)):
            row = stats[name]
            self.assertEqual(row["warnings"], warnings)
            self.assertEqual(sum(row["classes"].values()), warnings)
            self.assertEqual(row["classes"]["unobserved"], count)
            self.assertEqual(row["smallest_observed_margin"]["gate"], 1664)
            self.assertEqual(sum(row["unobserved_by_cell"].values()), count)

    def test_original_parity_error(self):
        report = json.loads((HERE / "fused_tt_dot4.json").read_text())
        self.assertEqual(report["failure"]["kind"], "pulse")
        failure = report["diagnostic"]
        row = failure["reads"][2]
        self.assertEqual((row["measured"], row["expected"]), (115, 123))
        self.assertEqual(row["measured"] ^ row["expected"], 1 << failure["bit"])
        output = circuit("dot4")["graph"]["outputs"][failure["bit"]]
        path = failure["path"]
        self.assertEqual(path[0]["id"], output)
        for gate, source in zip(path, path[1:]):
            self.assertIn(source["id"], gate["args"])
        self.assertEqual(path[-1]["op"], "sxor3")
        self.assertEqual(path[-1]["operands"], [0, 1, 0])
        one, zero = path[-1]["events"]
        self.assertEqual((one["bit"], zero["bit"]), (1, 0))
        self.assertLess(zero["rise_ps"], one["fall_ps"])

    def test_matched_keeper_control(self):
        failed = json.loads((HERE / "fused_tt_dot4.json").read_text())
        fixed = json.loads((HERE / "fused_tt_dot4_keeper.json").read_text())
        for key in ("source", "step_ps", "graph_sha256", "spine_wn_um", "taper"):
            self.assertEqual(failed[key], fixed[key], key)
        self.assertEqual([r["expected"] for r in failed["diagnostic"]["reads"]],
                         [r["word"] for r in fixed["q"]])
        self.assertTrue(all(row["old_gates_high"] == 0 for row in fixed["overlap"]))

    def test_keeper_pulses_overlap(self):
        control = json.loads((HERE / "fused_tt_dot4_keeper.json").read_text())
        trial = json.loads((HERE / "fused_tt_dot4_taper_keeper_wn1.15_720ps.json").read_text())
        self.assertEqual(control["graph_sha256"], trial["graph_sha256"])
        self.assertEqual(control["source"]["words"], trial["source"]["words"])
        self.assertEqual([row["word"] for row in control["q"]], [row["word"] for row in trial["q"]])
        for pulse in trial["overlap"]:
            self.assertGreater(pulse["before_first_old_output_ps"], 0)
            self.assertGreater(pulse["old_arithmetic_high"], 0)
            self.assertGreater(pulse["old_arithmetic_pending"], 0)

        fast = json.loads((HERE / "fused_ff_dot4_taper_keeper_wn1.15_550ps.json").read_text())
        self.assertEqual(fast["source"]["words"], trial["source"]["words"])
        for pulse in fast["overlap"]:
            self.assertLess(pulse["before_last_old_output_ps"], 0)
            self.assertGreater(pulse["old_arithmetic_high"], 0)
            self.assertEqual(pulse["old_arithmetic_pending"], 0)


if __name__ == "__main__":
    unittest.main()
