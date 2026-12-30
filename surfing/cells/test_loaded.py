"""Recheck the loaded majority comparison without a SPICE simulator."""

from hashlib import sha256
import json
import unittest

from balanced import compare


class LoadedMajority(unittest.TestCase):
    def test_loaded_delays(self):
        for variant in compare.VARIANTS:
            data = json.loads((compare.HERE / f"{variant}.json").read_text())
            self.assertEqual(data["library_sha256"], sha256(compare.library(variant).encode()).hexdigest())
            self.assertEqual(data["period_ps"], compare.PERIOD)
            self.assertEqual(data["phase_fraction"], compare.PHASE)
            self.assertEqual(data["sink_hop_ps"], compare.HOP)
            self.assertEqual(len(data["cases"]), 6)
            if variant == "resized":
                fine = data["ss_2_fine"]
                self.assertEqual(fine["failures"], [])
                for phase, delays in fine["delay_ps"].items():
                    nominal = data["cases"]["ss_2"]["delay_ps"][phase]
                    for a, b in zip(delays, nominal, strict=True):
                        self.assertAlmostEqual(a, b, delta=0.2)
                self.assertLess(max(fine["delay_ps"]["on"]), compare.HOP["ss"])
            for corner, hop in compare.HOP.items():
                with self.subTest(variant=variant, corner=corner):
                    off, on = [], []
                    for fo in (1, 2):
                        row = data["cases"][f"{corner}_{fo}"]
                        self.assertEqual(row["failures"], [])
                        self.assertLess(row["max_wrong_fraction"], 0.5)
                        self.assertTrue(0 < row["min_width_ps"] <= row["max_width_ps"] < compare.PERIOD[corner])
                        for phase in compare.PHASE:
                            values = row["delay_ps"][phase]
                            self.assertEqual(len(values), 8)
                            self.assertGreater(min(values), 0)
                        off.extend(row["delay_ps"]["off"])
                        on.extend(row["delay_ps"]["on"])
                    self.assertTrue(all(a < b for a, b in zip(on, off, strict=True)))
                    if variant in ("base", "extracted"):
                        self.assertGreater(max(on), min(off))
                    else:
                        self.assertLess(max(on), min(off))
                    if variant == "resized":
                        self.assertTrue(max(on) < hop < min(off))


if __name__ == "__main__":
    unittest.main()
