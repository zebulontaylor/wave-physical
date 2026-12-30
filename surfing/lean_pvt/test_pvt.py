"""Check the saved corner decks and independent timing controls offline."""

from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.lean_pvt.run import (
    CASES, HERE, PROFILE, check_overlap, circuit, clocks, connected, result, supply,
)
from surfing.lean_pvt.intersection import collect


def trace(case):
    return json.loads((HERE/"traces"/f"{case}.json").read_bytes())


class CornerTest(unittest.TestCase):
    def test_decks(self):
        for case, (corner, period, offset, delay, _) in CASES.items():
            with self.subTest(case=case):
                r = trace(case)
                kind, d = circuit(case)
                self.assertEqual((r["variant"], r["profile"], r["source"], r["pins"]),
                                 (kind, PROFILE, d["source"], d["pins"]))
                self.assertEqual(r["timing"]["corner"], corner)
                self.assertEqual(r["graph_sha256"], connected.fused.graph_hash(d["graph"]))
                self.assertEqual(r["data_offset_ps"], offset)
                self.assertEqual(period*r["read_cycles"]+r["read_shift_ps"], delay)
                self.assertEqual(r["inventory"], connected.inventory(d["deck"]))
                for file, text in connected.files(d, PROFILE).items():
                    saved = r["deck_sha256"] if file == "run.sp" else r["includes_sha256"][file]
                    self.assertEqual(saved, sha256(text.encode()).hexdigest(), file)
                n = len(d["source"]["words"])
                for key, count in [("root", 1), ("taps", sum(map(len, d["pins"]["spines"]))),
                                   ("leaves", sum(map(len, d["pins"]["leaves"])))]:
                    w = r["clock_windows"][key]
                    self.assertEqual(w["pulses"], n*count)
                    self.assertGreater(w["low_10_ps"][0], 0)
                if r["accepted"]:
                    self.assertTrue(r["launch_guard_passed"])
                    self.assertGreaterEqual(min(r["guard_ps"]), 20)
                    self.assertFalse(r["data_gaps"]["missed_reset"])
                    self.assertFalse(r["data_gaps"]["wrong_sequences"])
                    if d["name"] == "tile":
                        self.assertEqual(check_overlap(r, d), r["all_inputs_before_first_output"])

    def test_matched_tile(self):
        def hardware(d, row):
            # Compare the instance parameters and loads, including clock trees.
            devices = [line for line in d["deck"].splitlines() if line.startswith(("X", "C", "R"))]
            cells = {file: digest for file, digest in row["includes_sha256"].items()
                     if file != "models.spice"}
            return devices, cells, row["source"]["words"]

        tt = trace("tt_w095")
        cut2 = hardware(circuit("tt_w095")[1], tt)
        path = HERE.parent/"lean/traces/tail3_w095_inset_gds_tt_480_d70_s100.json"
        row = json.loads(path.read_bytes())
        d = connected.design.drive(connected.circuit("tail3_w095", 480, "tt"), 70)
        self.assertEqual(sha256(d["deck"].encode()).hexdigest(), row["deck_sha256"])
        self.assertTrue(row["accepted"])
        tail3 = hardware(d, row)
        for case in CASES:
            if not case.endswith("_w095"):
                continue
            with self.subTest(case=case):
                kind, d = circuit(case)
                r = trace(case)
                extended = kind == "tail3_w095"
                self.assertEqual(hardware(d, r), tail3 if extended else cut2)
                self.assertEqual(result(case, r)["prefill_um2"], 54430.9536 if extended else 54030.5696)
                self.assertTrue(r["accepted"])
                self.assertEqual(r["all_inputs_before_first_output"], case != "ss_w095")

    def test_fixed_read(self):
        hot = trace("tt100")
        nominal_deck = circuit("tt_w095")[1]["deck"]
        self.assertEqual(circuit("tt100")[1]["deck"],
                         nominal_deck.replace(".temp 25\n", ".temp 100\n"))
        control, = [r for r in hot["control_reads"] if r["shift_ps"] == -50]
        self.assertTrue(control["passed"])
        self.assertFalse(control["guarded"])
        self.assertEqual(control["guard_ps"], [17.5, 82.5])
        report = collect()
        self.assertEqual(report, json.loads((HERE/"intersection.json").read_bytes()))
        self.assertEqual(report["guarded_ps"], [1512.5, 1532.5])
        self.assertEqual(sum(c["launches"] for c in report["cases"].values()), 26)

    def test_low_supply(self):
        row = trace("tt175")
        self.assertEqual(row["supply_v"], 1.75)
        self.assertEqual(supply(circuit("tt175")[1], 1.8), circuit("tt_w095")[1])
        self.assertFalse(row["accepted"])
        self.assertEqual(row["failure"]["kind"], "guard")
        self.assertEqual(row["guard_ps"], [7.5, 82.5])
        self.assertFalse(row["data_gaps"]["missed_reset"])
        self.assertFalse(row["data_gaps"]["wrong_sequences"])
        self.assertTrue(row["launch_guard_passed"])
        self.assertGreater(min(o["before_first_old_output_ps"] for o in row["overlap"]), 0)
        self.assertNotIn("runts", row["clock_windows"]["leaves"])
        read = row["q"][4]["time_ps"]
        self.assertLess(read - row["q_thresholds"]["q18"]["90"]["rise_ps"][-1], 20)
        later, = [x for x in row["control_reads"] if x["cycles"] == 3]
        self.assertTrue(later["guarded"])
        self.assertEqual(later["guard_ps"], [47.5, 42.5])
        self.assertEqual(row["diagnostic"]["q"]["guarded_read_ps"][0],
                         collect()["guarded_ps"][1])

    def test_high_supply(self):
        row = trace("tt185")
        self.assertEqual(row["supply_v"], 1.85)
        self.assertEqual(supply(circuit("tt185")[1], 1.8), circuit("tt_w095")[1])
        self.assertFalse(row["accepted"])
        self.assertEqual(row["failure"]["kind"], "storage")
        self.assertTrue(row["launch_guard_passed"])
        self.assertFalse(row["data_gaps"]["missed_reset"])
        self.assertFalse(row["data_gaps"]["wrong_sequences"])
        self.assertNotIn("runts", row["clock_windows"]["leaves"])
        self.assertGreater(min(o["before_first_old_output_ps"] for o in row["overlap"]), 0)
        samples = row["diagnostic"]["scheduled_read"]["samples"]
        mask = sum(1 << i for i in (0, 10, 20, 30))
        self.assertEqual([s["unsettled_mask"] for s in samples], [0, 0, mask, 0, 0, 0])
        self.assertFalse(any(s["wrong_mask"] for s in samples))
        self.assertEqual(row["diagnostic"]["q"]["guarded_read_ps"], [1387.5, 1487.5])
        # Use interpolated crossings to bound the overlap independently of the sample grid.
        low = trace("tt175")
        settle = low["q_thresholds"]["q18"]["90"]["rise_ps"][-1] - low["edges"]["clk"]["rise_ps"][4]
        leave = row["q_thresholds"]["q10"]["90"]["fall_ps"][0] - row["edges"]["clk"]["rise_ps"][2]
        self.assertAlmostEqual(leave - settle, 3.742)
        self.assertLess(leave - settle, 2*20)

    def test_runt_control(self):
        r = trace("ff")
        self.assertFalse(r["accepted"])
        self.assertEqual(r["failure"]["kind"], "pulse")
        self.assertEqual(r["clock_windows"]["leaves"]["runts"], 660)
        self.assertTrue(r["diagnostic"]["q"]["q_passed"])

    def test_late_carry(self):
        runt, missing, repaired = [trace(k) for k in ("dot_ss", "dot_ss2040", "dot_ss_w085")]
        self.assertEqual(runt["failure"]["kind"], "pulse")
        self.assertEqual(missing["failure"]["kind"], "rail")
        self.assertTrue(repaired["accepted"])
        self.assertEqual(missing["source"], repaired["source"])
        self.assertEqual(missing["includes_sha256"], repaired["includes_sha256"])
        for r in (runt, missing, repaired):
            self.assertEqual(r["carry"][-1]["pin"], 301)
            self.assertFalse(r["data_gaps"]["missed_reset"])
        self.assertLess(missing["carry"][-1]["peak_v"], .5*missing["supply_v"])
        self.assertGreater(repaired["carry"][-1]["peak_v"], .9*repaired["supply_v"])
        self.assertGreater(repaired["carry"][-1]["ps"]["with_fast"],
                           missing["carry"][-1]["ps"]["with_fast"])

    def test_clock_reset(self):
        t = list(range(9))
        clk = [0, 1, 1, 0, 0, 1, 1, 0, 0]
        d = dict(pins=dict(spines=[["tap"]], leaves=[["leaf"]]), supply_v=1)
        signals = dict(clk=clk, tap=clk, leaf=clk.copy())
        self.assertEqual(clocks(d, t, signals)["leaves"]["pulses"], 2)
        signals["leaf"][1:3] = [.899999, .899999]
        with self.assertRaises(ValueError):
            clocks(d, t, signals)
        report = clocks(d, t, signals, allow_runts=True)
        self.assertEqual(report["leaves"]["runts"], 1)
        signals["leaf"] = clk.copy()
        signals["leaf"][3:5] = [.11, .11]
        with self.assertRaises(ValueError):
            clocks(d, t, signals)


if __name__ == "__main__":
    unittest.main()
