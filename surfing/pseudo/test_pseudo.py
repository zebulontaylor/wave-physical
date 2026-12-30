"""Offline checks for the loaded psbuf adder and fanout decks."""

import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.pseudo import fanout, run
from surfing.arithmetic import add2


class Decks(unittest.TestCase):
    def test_replacement(self):
        for relay, devices in (("sbuf", 26), ("psbuf", 12)):
            trial = run.Trial("tt", relay)
            body, _, _ = run.deck(trial)
            self.assertEqual(body.count(f" vdd {relay}\n"), 34)
            self.assertEqual(body.count(" surf_tap "), 11)
            self.assertEqual(body.count("Vclk "), 1)
            self.assertFalse(any(line.startswith("Vf") for line in body.splitlines()))
            area = run.inventory(relay)
            self.assertEqual(area["relays"]["transistor_count"], devices*34)
            self.assertEqual(area["mos"], 390 + devices*34)

    def test_only_arithmetic_assist_disabled(self):
        body, _, _ = run.deck(run.Trial("tt", "psbuf", "phase", critical=False))
        self.assertEqual(body.count("Cpad"), 5)
        self.assertEqual(body.count(" surf_tap "), 10)
        for level, gates in enumerate(run.STAGES):
            for out, op, *_ in gates:
                pin = f"f{level}" if op == "sbuf" else "0"
                self.assertIn(f" {pin} {out}t {out}f vdd ", body)

    def test_offsets(self):
        body, _, shifts = run.deck(run.Trial("tt", "psbuf", "stress", data_mv=25))
        self.assertEqual(len(shifts), 180+52)
        self.assertEqual(shifts["@m.xr4_0.xtt.xtop.mfet[delvto]"], .025)
        self.assertEqual(shifts["@m.xfneg0.xn.mfet[delvto]"], -.025)
        self.assertEqual(shifts["@m.xfclk13.xp.mfet[delvto]"], .025)
        self.assertEqual(body.count("print @"), len(shifts))
        self.assertEqual(body.count("alter @"), len(shifts))

    def test_launch_driver(self):
        for shift in (0, 25, -25):
            wide, base = (run.Trial("ss", "psbuf", mode, data_mv=shift)
                          for mode in ("driver", "stress"))
            text = run.deck(wide)[0]
            self.assertEqual(text.count("surf_tap wn=3.2"), 1)
            self.assertEqual(text.replace("surf_tap wn=3.2", "surf_tap wn=2.4")
                             .replace(wide.key, base.key), run.deck(base)[0])

    def test_complete_fanout(self):
        data = fanout.areas()
        self.assertEqual(json.loads((HERE/"areas.json").read_text()), data)
        for name, n in (("dot4", 143), ("tile", 572)):
            before, after = (data[name][k] for k in ("sbuf", "psbuf"))
            self.assertEqual(before["logic_graph_sha256"], after["logic_graph_sha256"])
            self.assertEqual(after["relay_instances"], n)
            self.assertEqual(before["mos"]-after["mos"], 14*n)
            self.assertLess(after["folded_um2"]["median"], before["folded_um2"]["median"])


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE/"results.json").read_text())
        cls.rows = cls.report["runs"]

    def test_sources(self):
        self.assertEqual(set(self.rows), {trial.key for trial in run.trials()})
        for p in run.SOURCES:
            self.assertEqual(self.report["source_sha256"][p], run.estimate.digest(run.SURF/p))
        for trial in run.trials():
            body, _, shifts = run.deck(trial)
            row = self.rows[trial.key]
            self.assertEqual(row["deck_sha256"], run.digest(body))
            self.assertEqual(row["overrides"], len(shifts))
            self.assertEqual(row["launches"], len(trial.args()["words"]))
        for relay in ("sbuf", "psbuf"):
            self.assertEqual(self.report["ports"][relay], run.inventory(relay))

    def test_consecutive_words(self):
        run.verify(self.rows)
        for trial in run.trials():
            row = self.rows[trial.key]
            if trial.mode == "late":
                marks = row["first_relay"]
                self.assertEqual(len(marks["a1t"]["rise_ps"]), 4)
                self.assertEqual(len(marks["f0"]["rise_ps"]), 4)
                self.assertEqual(row["late_overlap_ps"],
                                 round(marks["f0"]["fall_ps"][1]-marks["a1t"]["rise_ps"][1], 4))
            if not row["passed"]:
                self.assertIn(trial.key, run.REJECTED)
                continue
            words = trial.args()["words"]
            self.assertEqual(row["output_words"], [(w & 3)+(w >> 2) for w in words])
            self.assertGreater(row["min_rail_gap_ps"], 0)
            self.assertGreater(row["window_ps"][1], row["window_ps"][0])
            if trial.relay == "psbuf":
                for stage in row["levels"]:
                    self.assertGreater(stage["data_tap_overlap_ps"][0], 0)
            if trial.args().get("boundary"):
                self.assertEqual(row["q_sample_ps"], 2*row["period_ps"])
                self.assertGreaterEqual(row["q_min_swing_v"], .9*add2.PVT[trial.corner][0])
                self.assertGreaterEqual(row["q_margin_ps"], 20)
            if trial.mode in ("ports", "extracted"):
                self.assertEqual(sorted(words), list(range(16)))
                self.assertEqual(row["q_edges"], 22)
                self.assertGreater(row["overlap_ps"], 0)
            if trial.mode == "driver":
                self.assertGreaterEqual(min(row["launch_tap"]["peak_v"]), 1.26)
            if trial.mode == "phase":
                early, late = row["pair_rise_ps"]
                self.assertEqual(row["spread_ps"], [round(abs(b-a-row["period_ps"]), 4)
                                                     for a,b in zip(early, late, strict=True)])
                self.assertLess(max(row["spread_ps"]), 2*add2.LINKS[trial.corner][1])

    def test_fanout_words(self):
        for name, corner in [("dot4", "tt")]:
            suffix = "" if corner == "tt" else "_"+corner
            data = json.loads((HERE/f"{name}{suffix}.json").read_text())
            d = fanout.circuit(name, "psbuf", corner)
            self.assertEqual(data["deck_sha256"], run.digest(d["deck"]))
            self.assertEqual(data["graph_sha256"], fanout.optimized.graph_hash(d["graph"]))
            self.assertEqual(data["source"], d["source"])
            self.assertEqual(data["summary"], fanout.summary(data))
            words = data["source"]["words"]
            self.assertEqual(len(words), 6)
            self.assertEqual(words[-1], words[-2])
            expected = [fanout.tile.graph.reference(name, w) for w in words]
            self.assertEqual(expected, [row["word"] for row in data["q"]])
            self.assertEqual(expected, [row["word"] for row in data["outputs"]])
            self.assertGreater(data["relays"]["min_overlap_ps_node_launch"][0], 0)
            n = sum(g["op"] == "sbuf" for g in d["graph"]["nodes"])
            self.assertEqual(data["relays"]["pulses"], n*len(words))
            for row in data["levels"]:
                self.assertGreaterEqual(row["min_data_peak_v"], .9*d["supply_v"])
                self.assertGreaterEqual(row["min_fast_peak_v"], .9*d["supply_v"])
                self.assertGreater(row["min_low_gap_ps"], 0)


if __name__ == "__main__":
    unittest.main()
