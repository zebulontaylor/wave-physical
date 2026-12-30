"""Rebuild the threshold assignments, decks and stored timing comparisons."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from surfing.lean import connected
from surfing.lean_ocv import offsets, run, screen

HERE = Path(__file__).resolve().parent


class Thresholds(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.screen = json.loads((HERE / "screen.json").read_text())
        cls.profile = cls.screen["profile"]
        cls.d = connected.design.drive(connected.circuit("cut2", 480), 70)
        cls.graph = cls.d["graph"]
        cls.shifts = offsets.tile_offsets(cls.graph, cls.profile)

    def test_row_split_excludes_the_timing_path_and_relays(self):
        self.check_assignment(self.d, self.shifts)
        profile, d, _ = run.circuit("tt480_tail3_w095")
        self.check_assignment(d, offsets.tile_offsets(d["graph"], profile))

    def check_assignment(self, d, shifts):
        # Independently check the output-cone assignment against the two
        # distribution trees serving each row at every level.
        ops = {n["id"]: n["op"] for n in d["graph"]["nodes"]}
        sites = Counter((key.split(".")[1], value) for key, value in shifts.items())
        for group in d["pins"]["leaves"][1:]:
            for j, pin in enumerate(group):
                i = int(pin[1:])
                shift = .025 if j*2 < len(group) else -.025
                self.assertEqual(sites.pop((f"xg{i}", shift), 0),
                                 offsets.EVALUATORS.get(ops[i], 0))
        self.assertFalse(sites)
        self.assertEqual(Counter(shifts.values()), {.025: 3032, -.025: 3032})
        deck = offsets.alter(d["deck"], shifts)
        body = "".join(line for line in deck.splitlines(True)
                       if not line.startswith(("alter ", "print ")))
        self.assertEqual(body, d["deck"])

    def test_readback_rejects_duplicates_missing_devices_and_wrong_signs(self):
        key = next(iter(self.shifts))
        shifts = {key: .025}
        line = f"{key} = 2.5000e-02\n"
        offsets.verify(shifts, line)
        for invalid in ("", line+line, line.replace("2.5", "-2.5")):
            with self.assertRaises(ValueError):
                offsets.verify(shifts, invalid)

    def test_gate_decks_and_pulses(self):
        rows = self.screen["results"]
        self.assertEqual(len(rows), 60)
        for case, r in zip(screen.cases(self.profile), rows, strict=True):
            info, shifts, _, _, words, _ = case
            self.assertEqual(info, {key: r[key] for key in info})
            self.assertEqual(len(shifts), offsets.EVALUATORS[r["op"]] if r["mv"] else 0)
            self.assertEqual(len(set(zip(words, words[1:]))), len(words)-1)
            if r["phase_ps"] is None:
                continue
            self.assertTrue(r["passed"])
            self.assertGreaterEqual(r["min_peak_v"], 1.62)
            self.assertGreaterEqual(r["min_precharge_v"], 1.62)
            self.assertLess(r["max_quiet_v"], .9)
            self.assertLessEqual(r["max_gap_v"], .18)
        self.assertEqual({(r["op"], r["mv"]) for r in rows if not r["passed"]},
                         {("sxor", 25), ("smaj", 25), ("sxor3", -25),
                          ("sxor3", 0), ("sxor3", 25)})

    def test_inset(self):
        data = self.check_pair("inset_gds")
        a, b = data["nominal"], data["split"]
        self.assertEqual(a["guard_ps"], [12.5, 12.5])
        self.assertEqual(a["failure"]["kind"], "guard")
        self.assertEqual(b["failure"]["kind"], "pulse")
        self.assertEqual(len(b["pulses"]["runts"]), 6)
        self.assertEqual([e["gate"] for e in b["pulses"]["wrong_sequences"]], [1201, 1205, 1217])
        self.assertEqual(set(b["staggered"][1]["failures"]), {"q7", "q8", "q9", "q17"})
        for first, second in zip(a["xor3"], b["xor3"], strict=True):
            self.assertGreater(first["assist_overlap_ps"], second["assist_overlap_ps"])
            self.assertGreater(first["peak_v"], 1.62)
            self.assertLess(second["peak_v"], .9)

    def test_strong(self):
        data = self.check_pair("strong_gds")
        a, b = data["nominal"], data["split"]
        self.assertEqual(a["guard_ps"], [27.5, 27.5])
        self.assertTrue(a["accepted"])
        self.assertFalse(b["accepted"])
        self.assertEqual(b["failure"]["kind"], "pulse")
        self.assertEqual(len(b["pulses"]["runts"]), 3)
        self.assertEqual([e["gate"] for e in b["pulses"]["wrong_sequences"]], [1201, 1205])
        self.assertEqual(set(b["staggered"][1]["failures"]), {"q7", "q8", "q17"})

    def test_trimmed_timing_chain(self):
        self.check_pair("tt_w095")

    def test_tail3_480(self):
        data = self.check_pair("tt480_tail3_w095")
        self.assertEqual(data["split_minus_nominal"]["common"]["guarded_ps"], [1472.5, 1562.5])
        for key in ("nominal", "split"):
            self.assertTrue(data[key]["accepted"])
            self.assertGreater(data[key]["min_fast_overlap_ps"], 0)
            reads = {c["read_ps"]: c for c in data[key]["read_controls"]}
            for delay in (1500, 1538, 1540):
                self.assertGreaterEqual(min(reads[delay]["guard_ps"]), 20)

    def test_tail3_440(self):
        data = self.check_pair("tt440_tail3_w095")
        self.assertEqual(data["split_minus_nominal"]["common"]["guarded_ps"], [1482.5, 1522.5])
        for key in ("nominal", "split"):
            self.assertTrue(data[key]["accepted"])
            self.assertGreater(data[key]["min_fast_overlap_ps"], 0)
            reads = {c["read_ps"]: c for c in data[key]["read_controls"]}
            self.assertGreaterEqual(min(reads[1500]["guard_ps"]), 20)
            for delay in (1538, 1540):
                self.assertLess(reads[delay]["guard_ps"][1], 20)

    def test_tail3_460(self):
        data = self.check_pair("tt460_tail3_w095")
        self.assertEqual(data["split_minus_nominal"]["common"]["guarded_ps"], [1477.5, 1542.5])
        for key in ("nominal", "split"):
            self.assertTrue(data[key]["accepted"])
            self.assertGreater(data[key]["min_fast_overlap_ps"], 0)
            reads = {c["read_ps"]: c for c in data[key]["read_controls"]}
            for delay in (1500, 1520, 1538, 1540):
                self.assertGreaterEqual(min(reads[delay]["guard_ps"]), 20)

    def check_pair(self, case):
        profile, d, read = run.circuit(case)
        data = json.loads((HERE / f"{case}.json").read_text())
        self.assertEqual(data["profile"], profile)
        self.assertEqual(data["source"], d["source"])
        self.assertEqual(data["read_ps"], read)
        self.assertEqual(data["spine_wn_um"], d["wn"])
        self.assertEqual(data["data_offset_ps"], d["data_offset_ps"])
        self.assertEqual(data["verified_devices_by_mv"], {"25": 3032, "-25": 3032})
        tail = case in run.TAIL3
        self.assertEqual(data["design"], "tail3_w095" if tail else "cut2")
        self.assertEqual(data["data_pairs"], 1240 if tail else 1224)
        self.assertEqual(data["timing_leaves"], 1048 if tail else 1032)
        if tail:
            period = d["source"]["period_ps"]
            # The 460 ps nominal archive reads this trace 20 ps earlier.
            suffix = (1500 if period == 460 else read) - 3*period
            original = HERE.parent / f"lean/traces/tail3_w095_{profile}_tt_{period}_d70_s{suffix}.json"
        elif case == "tt_w095":
            original = HERE.parent / "lean_pvt/traces/tt_w095.json"
        else:
            original = HERE.parent / f"lean/traces/cut2_{profile}_tt_480_d70_s{read-1440}.json"
        matched = json.loads(original.read_text())
        if case == "tt460_tail3_w095":
            for sample in matched["q"]:
                sample["time_ps"] += 20
            before, after = matched["guard_ps"]
            matched["guard_ps"] = [before+20, after-20]
        for key in ("samples_sha256", "deck_sha256", "includes_sha256", "q", "guard_ps"):
            self.assertEqual(data["nominal"][key], matched[key])
        for key, shifts in [("nominal", {}), ("split", offsets.tile_offsets(d["graph"], profile))]:
            r = data[key]
            files = connected.files(d, profile)
            deck = offsets.alter(files.pop("run.sp"), shifts)
            self.assertEqual(r["deck_sha256"], sha256(deck.encode()).hexdigest())
            self.assertEqual(r["graph_sha256"], connected.fused.graph_hash(d["graph"]))
            for name, s in files.items():
                self.assertEqual(r["includes_sha256"][name], sha256(s.encode()).hexdigest())
            if profile == self.profile:
                for name, value in self.screen["includes_sha256"].items():
                    self.assertEqual(r["includes_sha256"][name], value)
            period = d["source"]["period_ps"]
            controls = r["read_controls"]
            reads = {2*period, 3*period, 1460, 1480, read}
            if tail:
                reads.update((1500, 1538, 1540))
                if r["accepted"]:
                    self.assertTrue(r["all_inputs_before_first_output"])
                    self.assertGreater(r["min_lead_ps"], 0)
            self.assertEqual([c["read_ps"] for c in controls], sorted(reads))
            self.assertGreater(controls[0]["wrong"], 0)
            for control in controls:
                stamp = control["read_ps"]
                if control["center_ok"]:
                    lo, hi = r["common"]["stable_ps"]
                    self.assertEqual(control["guard_ps"], [stamp-lo, hi-stamp])
                else:
                    self.assertGreater(control["wrong"]+control["unsettled"], 0)
            self.assertEqual(r["clock_pulses"]["leaves"]["pulses"], data["timing_leaves"]*6)
            self.assertNotIn("runts", r["clock_pulses"]["leaves"])
            self.assertFalse(r["data_gaps"]["missed_reset"])
            for name in ("ramp_end_to_rise", "fall_to_next_ramp"):
                self.assertGreater(r["input_margins"]["tx_10pct"][name]["ps"], 0)
            if "min_data_peak_v" in r:
                self.assertGreaterEqual(r["min_data_peak_v"], 1.62)
                self.assertGreaterEqual(r["min_timing_leaf_peak_v"], 1.62)
                self.assertLess(r["max_inactive_v"], .9)
                self.assertFalse(r["pulses"]["wrong_sequences"])
                self.assertFalse(r["pulses"]["runts"])
            for x in r["xor3"]:
                lo, hi = x["assist_ps"]
                start = x["ready_ps"]
                overlap = min(hi, start+x["overlap_ps"])-max(lo, start)
                self.assertAlmostEqual(x["assist_overlap_ps"], overlap, delta=.001)
            self.check_windows(data, r)
        self.check_wave_changes(data)
        return data

    def check_windows(self, data, r):
        pins = {}
        for group in r["staggered"]:
            idx = [i for i in range(40) if i % 10 in group["bits"]]
            windows = group["by_pin_ps"]
            self.assertEqual(set(windows) | set(group["failures"]), {f"q{i}" for i in idx})
            self.assertFalse(set(windows) & set(group["failures"]))
            pins.update(windows)
            if group["failures"]:
                self.assertNotIn("guard_ps", group)
                continue
            lo = max(w[0] for w in windows.values())
            hi = min(w[1] for w in windows.values())
            self.assertEqual(group["stable_ps"], [lo, hi])
            self.assertEqual(group["guard_ps"], [group["read_ps"]-lo, hi-group["read_ps"]])
        if len(pins) == 40:
            low, high = max(w[0] for w in pins.values()), min(w[1] for w in pins.values())
            if high-low >= 40:
                self.assertEqual(r["common"]["guarded_ps"], [low+20, high-20])
        if r.get("q"):
            read = data["read_ps"]
            low, high = r["common"]["stable_ps"]
            self.assertEqual(r["guard_ps"], [read-low, high-read])
            self.assertEqual(r["accepted"], min(r["guard_ps"]) >= 20)
            for i, (word, q) in enumerate(zip(data["source"]["words"], r["q"], strict=True)):
                self.assertEqual(q["word"], connected.measure.graph.reference("tile", word))
                self.assertEqual(q["time_ps"], data["source"]["rise_ps"]+i*data["source"]["period_ps"]+read)
        else:
            self.assertFalse(r["accepted"])

    def check_wave_changes(self, data):
        a, b = data["nominal"], data["split"]
        comparison = data["split_minus_nominal"]
        self.assertNotEqual(a["samples_sha256"], b["samples_sha256"])
        self.assertEqual(a["includes_sha256"], b["includes_sha256"])
        if "common" in a and "common" in b:
            low = max(r["common"]["stable_ps"][0] for r in [a, b])
            high = min(r["common"]["stable_ps"][1] for r in [a, b])
            self.assertEqual(comparison["common"]["stable_ps"], [low, high])
            self.assertEqual(comparison["common"]["guarded_ps"],
                             [low+20, high-20] if high-low >= 40 else None)
        else:
            self.assertIsNone(comparison["common"])
        skipped = []
        for i, row in enumerate(comparison["rows"]):
            self.assertEqual(sum(s["events"]+6*len(s["excluded"]) for s in row["stages"]),
                             2952 if data["design"] == "tail3_w095" else 2904)
            skipped.extend(g for s in row["stages"] for g in s["excluded"])
            if "output_rise_ps" in b:
                changes = [round(y[bit]-x[bit], 3)
                           for x, y in zip(a["output_rise_ps"], b["output_rise_ps"], strict=True)
                           for bit in range(i*20, i*20+20)]
                self.assertEqual(row["output_rises"], len(changes))
                self.assertEqual(row["output_rise_ps"], [min(changes), max(changes)])
                self.assertEqual(row["earlier"], sum(dt < 0 for dt in changes))
                self.assertEqual(row["later"], sum(dt > 0 for dt in changes))
        self.assertEqual(sorted(skipped), [r["gate"] for r in b["pulses"]["wrong_sequences"]])
