"""Check supply integration, generated decks and the fixed-read carry experiment."""

import gzip
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from surfing.compile.emit import metadata
from surfing.voltage_energy.compare import compare
from surfing.voltage_energy.current import CLOCK, integrate, pack_samples
from surfing.voltage_energy.trial import CONTROL, HERE, PILOT, circuit, dot, held_words, previous, setting

EDA = HERE.parents[2]/"wave-eda"
EVIDENCE = HERE/"evidence"
CASES = ("pilot", "low", "control", "fast")


def report(case):
    return json.loads((EVIDENCE/case/"results.json").read_text())


class Current(unittest.TestCase):
    def test_signed_return(self):
        # Half the delivered charge returns to Vdd. Half the load is timing.
        t = [0, 2, 4, 6, 8]
        supply = [-1, -1, 0, .5, .5]
        probes = {k: [0]*5 for k in CLOCK}
        probes.update(spine=[.5, .5, 0, -.25, -.25], sbuf=[.5, .5, 0, -.25, -.25])
        raw = pack_samples(t, supply, probes)
        r = dict(samples=5, step_ps=2, current_sha256=sha256(raw).hexdigest(),
                 source=dict(words=[1, 0], rise_ps=1, period_ps=3, stop_ps=8),
                 supply_v=1.4, energy_pj=2.1)
        result = integrate(raw, r)
        self.assertEqual(result["clock"]["burst_pj"], 1.05)
        self.assertLess(result["total"]["tail_pj"], 0)
        with self.assertRaises(ValueError):
            integrate(raw[24:], r)
        with self.assertRaises(ValueError):
            integrate(raw, dict(r, supply_v=1.8))
        with self.assertRaises(ValueError):
            pack_samples(t, supply, dict(probes, sbuf=[0]*5))

    def test_voltages(self):
        for mv in (1399, 1801, 1.4):
            with self.assertRaises(ValueError):
                circuit({}, PILOT, mv, 1200, 600, 115)


class Evidence(unittest.TestCase):
    def test_inputs(self):
        words = held_words()
        halves = [v for w in words for v in (w & 65535, w >> 16)]
        self.assertEqual(len(set(halves)), 12)
        self.assertTrue(previous().isdisjoint(halves))
        self.assertEqual(list(map(dot, words)), [416, 511, 512, 46, 512, 511])
        pilot = report("pilot")
        with self.assertRaises(ValueError):
            setting("low", dict(pilot, errors={"driver": 1}))
        with self.assertRaises(ValueError):
            setting("low", dict(pilot, supply_v=1.8))
        with self.assertRaises(ValueError):
            setting("low", dict(pilot, read_ps=3000))

    def test_pulses(self):
        for case in ("pilot", "low", "control"):
            with self.subTest(case=case):
                r = report(case)
                words, mv, period, high, offset, read = setting(case, report("pilot"))
                self.assertEqual((r["verdict"], r["errors"], r["first"]), ("pass", {}, {}))
                self.assertEqual((r["supply_v"], r["data_offset_ps"]), (mv/1000, offset))
                self.assertEqual(r["source"]["words"], list(words))
                self.assertEqual(r["expected"], list(map(dot, words)))
                self.assertEqual((r["source"]["period_ps"], r["source"]["high_ps"]), (period, high))
                self.assertFalse(r["launch"]["failures"])
                self.assertGreater(min(r["launch"]["min_hold_ps"], r["launch"]["min_setup_ps"]), 0)
                self.assertGreater(r["joint_low"]["ps"], 0)
                for check in ("gap", "overlap"):
                    self.assertGreater(r["inputs_at_half_supply"][check]["ps"], 0)
                for group, count in (("taps", 12), ("timing", 274), ("transmitters", 64), ("gates", 242)):
                    quality = r["quality"][group]
                    self.assertEqual(quality["observed_rises"], count*len(words))
                    self.assertEqual(quality["incomplete_groups"], 0)
                    self.assertGreaterEqual(quality["min_peak"]["volts"], .9*r["supply_v"])
                    self.assertLessEqual(quality["max_reset"]["volts"], .1*r["supply_v"])
                q = r["q"]
                self.assertEqual(q["fixed"], read is not None)
                if read is None:
                    a, b = max(r["common_q_bands_ps"], key=lambda p: p[1]-p[0])
                    read = round((a+b)/2)
                self.assertEqual(q["read_ps"], read)
                self.assertEqual(r["read_ps"], read)
                self.assertGreaterEqual(min(q["margin_ps"]), 20)
                for j, (sample, expected) in enumerate(zip(q["samples"], r["expected"], strict=True)):
                    self.assertEqual(sample["time_ps"], r["source"]["rise_ps"]+period*j+read)
                    self.assertEqual(int(sample["high"], 16), expected)
                    self.assertEqual((int(sample["unknown"], 16), sample["bad_bits"]), (0, 0))

    def test_energy(self):
        ref = json.loads((CONTROL/"weak_dot_test.json").read_text())
        for case in CASES:
            with self.subTest(case=case):
                r = report(case)
                for key in ("graph_sha256", "includes_sha256", "cells", "corner", "temperature_c",
                            "step_ps", "annotation", "profile"):
                    self.assertEqual(r[key], ref[key])
                raw = gzip.decompress((EVIDENCE/case/"current.iv.gz").read_bytes())
                self.assertEqual(integrate(raw, r), r["energy"])
                self.assertAlmostEqual(sum(r["family_pj"].values()), r["energy_pj"], delta=1e-5)
                self.assertAlmostEqual(sum(r["family_pj"][k] for k in CLOCK),
                                       r["energy"]["clock"]["burst_pj"], delta=1e-5)

    def test_comparison(self):
        result = compare(EVIDENCE)
        self.assertEqual(result["occupied_start"], 3)
        self.assertAlmostEqual(result["burst_saving_pct"], 41.1, delta=.05)
        self.assertLess(result["low"]["burst_pj"], result["control"]["burst_pj"])
        self.assertLess(result["low"]["occupied_mw"], result["control"]["occupied_mw"])
        budgets = result["independent_dot_projection"]
        self.assertGreater(budgets["burst_pj"]["remaining_4x"], 0)
        self.assertLess(budgets["occupied_pj"]["remaining_4x"], 0)
        self.assertGreater(budgets["changed_pj"]["remaining_4x"], 0)
        self.assertTrue(all(b["four_copies"] > b["budget_2x"] for b in budgets.values()))

    def test_overlap(self):
        r = report("low")
        self.assertEqual(len(r["overlap"]), len(held_words())-1)
        self.assertEqual(min(x["old_arithmetic_high"] for x in r["overlap"]), 63)
        self.assertEqual(min(x["before_first_old_output_ps"] for x in r["overlap"]), -9.508)

    def test_original_rate_fails(self):
        r = report("fast")
        self.assertEqual(r["source"]["words"], list(PILOT))
        self.assertEqual(r["verdict"], "fail")
        self.assertEqual(r["errors"], {"timing": 160, "launch": 32, "driver": 67,
                                       "receiver": 5, "q": 1})
        self.assertFalse(r["common_q_bands_ps"])
        timing = r["quality"]["timing"]
        self.assertEqual(timing["observed_rises"], timing["expected_rises"])
        self.assertLess(timing["min_peak"]["volts"], .9*r["supply_v"])
        self.assertEqual(r["joint_low"]["samples"], 0)
        with self.assertRaises(ValueError):
            setting("low", r)

    @unittest.skipUnless(shutil.which("yosys"), "Yosys needed to regenerate the graph")
    def test_decks(self):
        with TemporaryDirectory() as out:
            subprocess.run([sys.executable, "-B", "-m", "surfing.lower", "frontend/dot4.json",
                            "../wave-array/rtl/dot4.sv", "--mapper", "auto", "--scheduler", "auto",
                            "--score", "energy", "--duplicate", "--capture-lead", "2", "--out", out],
                           check=True, cwd=EDA, stdout=subprocess.PIPE)
            graph = json.loads((Path(out)/"dot4_wave.json").read_text())
        for case in CASES:
            with self.subTest(case=case):
                d, counts, sensors = circuit(graph, *setting(case, report("pilot"))[:-1])
                r = report(case)
                self.assertEqual(metadata(d)["deck_sha256"], r["deck_sha256"])
                self.assertIn(f'Vdd vdd 0 {r["supply_v"]}\n', d["deck"])
                self.assertEqual(d["deck"].count(" 0 6f\n"), 10)
                if r["supply_v"] == 1.4:
                    self.assertNotIn("1.8", d["deck"].split("Xb0_neg0")[0])
                self.assertEqual(counts, r["counts"])
                self.assertEqual(sensors, sorted(r["family_pj"]))
                for name, text in d["cell_files"].items():
                    self.assertEqual(sha256(text.encode()).hexdigest(), r["includes_sha256"][name])


if __name__ == "__main__":
    unittest.main()
