"""Check the saved gate sweeps offline with Python's standard library."""

from hashlib import sha256
import json
import unittest

import sweep


def span(pair):
    return pair[1] - pair[0]


class PulseTest(unittest.TestCase):
    def test_interpolate_and_reject_bad_counts(self):
        self.assertEqual(sweep.pulses([0, 2, 4, 6], [0, 1.8, 1.8, 0], 1), ([1], [4]))
        for volts in ([0, 0], [0, 1.8], [0, 1.2, 0], [0, 1.8, 0, 1.8, 0]):
            with self.subTest(volts=volts), self.assertRaises(ValueError):
                sweep.pulses(range(len(volts)), volts, 1)


class SavedSweepTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = json.loads((sweep.HERE / "results.json").read_text())

    def test_inputs(self):
        saved = self.raw
        self.assertEqual(saved["revision"], sweep.REV)
        self.assertEqual(saved["phase_ps"], sweep.PHASE)
        self.assertEqual(saved["shift_mv"], {"minus": -25, "plus": 25})
        self.assertEqual(set(saved["curves"]), set(sweep.CORNERS))
        self.assertEqual(set(saved["source_sha256"]), {"and.spice", "models.sha256", "sweep.py"})
        for path, digest in saved["source_sha256"].items():
            self.assertEqual(sha256((sweep.HERE / path).read_bytes()).hexdigest(), digest, path)

    def test_phase_response_and_threshold_shifts(self):
        for c, curve in self.raw["curves"].items():
            mismatch = self.raw["mismatch"][c]
            cases = [mismatch["minus"], curve, mismatch["plus"]]
            minima = [min(v["delay_ps"]) for v in cases]
            self.assertLess(minima[0], minima[1])
            self.assertLess(minima[1], minima[2])
            hop, _ = sweep.operating_point(curve)
            for case in cases:
                delays, slow = case["delay_ps"], case["unassisted_ps"]
                self.assertEqual(len(delays), len(sweep.PHASE))
                self.assertEqual(len(case["width_ps"]), len(delays))
                self.assertTrue(0 < min(delays) < hop < slow)
                self.assertAlmostEqual(delays[0], slow, delta=0.1)
                self.assertAlmostEqual(delays[-1], slow, delta=0.1)
                self.assertTrue(0 < min(case["width_ps"]) <= max(case["width_ps"]) < case["recovery_ps"])
                # At the leading crossing the map x -> x + delay(x) - hop contracts.
                segments = [b-a for a, b in zip(delays, delays[1:]) if a >= hop > b]
                self.assertEqual(len(segments), 1)
                self.assertTrue(0 < 1 + segments[0]/(sweep.PHASE[1]-sweep.PHASE[0]) < 1)
        self.assertGreater(min(self.raw["curves"]["ss"]["delay_ps"]),
                           self.raw["curves"]["ff"]["unassisted_ps"])

    def test_direct_cascade(self):
        for c, cases in self.raw["cascade"].items():
            hop, launches = sweep.operating_point(self.raw["curves"][c])
            for percent, case in cases.items():
                self.assertAlmostEqual(case["hop_ps"], hop*int(percent)/100, places=5)
                self.assertAlmostEqual(case["period_ps"], 24*hop, places=5)
                self.assertEqual(case["phase_ps"][0], [round(v, 3) for v in launches[1:]])
                self.assertEqual(len(case["phase_ps"]), 7)
                self.assertEqual(len(case["width_ps"]), 7)
                self.assertTrue(all(0 < min(w) <= max(w) < 24*hop for w in case["width_ps"]))
            self.assertAlmostEqual(span(cases["0"]["phase_ps"][-1]), hop, delta=0.1)
            self.assertTrue(0 < span(cases["100"]["phase_ps"][-1]) < hop)
        ss = self.raw["cascade"]["ss"]
        self.assertLess(span(ss["115"]["phase_ps"][-1]), span(ss["100"]["phase_ps"][-1]))
        self.assertLess(self.raw["mismatch"]["ss"]["minus"]["unassisted_ps"], ss["120"]["hop_ps"])
        fine = self.raw["ss_cascade_1ps"]
        for pair, reference in zip(fine["phase_ps"], ss["100"]["phase_ps"], strict=True):
            for arrival, target in zip(pair, reference, strict=True):
                self.assertAlmostEqual(arrival, target, delta=0.5)

    def test_spurious_events(self):
        for cases in self.raw["noise"].values():
            self.assertEqual([c["assist_um"] if c["enabled"] else None for c in cases],
                             [None, 0.42, 0.8, 1.6, 3.2])
            for c in cases:
                points = zip(c["noise_mv"], c["next_peak_v"], strict=True)
                self.assertEqual(c["noise_mv"][0], 0)
                self.assertLess(c["next_peak_v"][0], 0.9)
                first = min(mv for mv, peak in points if peak >= 0.9)
                self.assertEqual(c["first_false_mv"], first)
            self.assertGreater(cases[2]["first_false_mv"], cases[-1]["first_false_mv"])
            self.assertLess(cases[2]["quiet_peak_v"], cases[-1]["quiet_peak_v"])


if __name__ == "__main__":
    unittest.main()
