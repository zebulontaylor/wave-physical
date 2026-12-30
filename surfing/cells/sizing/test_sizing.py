"""Verify the complete cell inventory, phase measurements and pulse checks offline."""

import csv
from itertools import product
import json
import unittest

from match import CORNERS, HERE, pulse, sweep
from noise import AMPLITUDES
from collect import FILES, GROUPS, digest, limits
from track import BITS, DEPTH, EXTRA_FF, PERIOD, TAPER_UM


class Sizing(unittest.TestCase):
    def test_weak_and_wrong_rail(self):
        time = [0, 10, 20, 30]
        volts = {"yt": [0, 1.61, 1.61, 0], "yf": [0]*4}
        runts = {}
        pulse(time, volts, "y", True, 1.8, runts)
        self.assertEqual(runts, {"yt": 1.61})
        volts["yf"][1] = .9
        with self.assertRaises(ValueError):
            pulse(time, volts, "y", True, 1.8, {})

    def test_measurements(self):
        result = json.loads((HERE/"results.json").read_text())
        self.assertEqual(result["model_revision"], sweep.REV)
        self.assertEqual(result["source_sha256"], {f:digest(HERE/f) for f in FILES})
        path = HERE/"cells.csv"
        self.assertEqual(result["cells_sha256"], digest(path))
        with path.open(newline="") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), len(GROUPS)*72)
        for family, drive, corner in GROUPS:
            c = CORNERS[corner]
            group = [r for r in rows if (r["family"], r["drive"], r["corner"])
                     == (family, drive, corner)]
            summary = limits(group)
            self.assertEqual(result["groups"][f"{family}_{drive}_{corner}"], summary)
            for r in group:
                self.assertTrue(0 < float(r["delay_ps"]) < float(r["reset_ps"]) < 6*c.width)
                self.assertTrue(0 < float(r["width_ps"]) < float(r["reset_ps"]))
                self.assertTrue(0 <= float(r["quiet_peak"]) < .5)
                if r["runt_v"]:
                    peaks = json.loads(r["runt_v"])
                    self.assertTrue(peaks)
                    for value in peaks.values():
                        self.assertTrue(.5*c.volts <= value < .9*c.volts)
            if family == "sized":
                self.assertLess(summary["max_assisted_ps"], summary["min_unassisted_ps"])
                self.assertFalse(any(r["mode"] == "on" and r["runt_v"] for r in group))
        for drive, corner in product(("ideal", "live"), CORNERS):
            before = result["groups"][f"base_{drive}_{corner}"]
            after = result["groups"][f"sized_{drive}_{corner}"]
            self.assertGreater(before["max_assisted_ps"], before["min_unassisted_ps"])
            self.assertGreater(after["min_unassisted_ps"], after["max_assisted_ps"])

    def test_timing_probe(self):
        result = json.loads((HERE/"results.json").read_text())
        self.assertEqual(result["taper_width_um"], TAPER_UM)
        for corner, c in CORNERS.items():
            probe = result["probes"][corner]
            for name in ("rise_ps", "peak_v", "width_ps"):
                self.assertEqual(len(probe[name]), 7)
            self.assertTrue(all(x >= .9*c.volts for x in probe["peak_v"]))
            self.assertTrue(all(x > 0 for x in probe["width_ps"]))
            hop = probe["rise_ps"][-1]-probe["rise_ps"][-2]
            for drive in ("ideal", "live"):
                summary = result["groups"][f"sized_{drive}_{corner}"]
                self.assertLess(summary["max_assisted_ps"], hop)
                self.assertLess(hop, summary["min_unassisted_ps"])

    def test_majority_repeat(self):
        result = json.loads((HERE/"results.json").read_text())
        fine = result["majority"]["refine_live_tt"]
        self.assertEqual(fine["step_ps"], CORNERS["tt"].step/2)
        failure, = fine["runts"]
        self.assertEqual((failure["pattern"], failure["mode"]), ("011", "off"))
        self.assertLess(failure["runt_v"]["yt"], .9*CORNERS["tt"].volts)
        for drive, corner in product(("ideal", "live"), CORNERS):
            trial = result["majority"][f"repair_{drive}_{corner}"]
            self.assertEqual(trial["runts"], [])
            self.assertEqual((len(trial["on_ps"]), len(trial["off_ps"])), (8, 8))
            probe = result["probes"][corner]["rise_ps"]
            hop = probe[-1]-probe[-2]
            self.assertLess(max(trial["on_ps"]), hop)
            self.assertGreater(min(trial["off_ps"]), hop)

    def test_series_noise(self):
        result = json.loads((HERE/"results.json").read_text())
        for family, corner in product(("base", "sized"), CORNERS):
            trials = result["noise"][f"{family}_{corner}"]["trials"]
            self.assertEqual([r["inject_percent"] for r in trials], AMPLITUDES)
            self.assertFalse(trials[0]["false_event"])
            self.assertTrue(trials[-1]["false_event"])
            for trial in trials:
                self.assertEqual(trial["false_event"],
                                 trial["response_peak_v"] >= .5*CORNERS[corner].volts)

    def test_skew_and_storage(self):
        result = json.loads((HERE/"results.json").read_text())
        self.assertEqual((result["bits"], result["depth"], result["tx_extra_ff"]),
                         (BITS, DEPTH, EXTRA_FF))
        self.assertEqual(set(result["tracks"]), set(CORNERS))
        for corner, track in result["tracks"].items():
            period = PERIOD[corner]
            self.assertEqual(period, track["period_ps"])
            self.assertEqual(len(track["skew_ps"]), DEPTH+1)
            for side in "ab":
                self.assertEqual(len(track["phase_ps"][side]), DEPTH+1)
                self.assertEqual(len(track["stable_ps"][side]), len(BITS))
                self.assertTrue(all(min(margins) > 0 for margins in track["stable_ps"][side]))
            for level, skew in enumerate(track["skew_ps"]):
                self.assertEqual(len(skew), len(BITS))
                a, b = (track["phase_ps"][side][level] for side in "ab")
                self.assertEqual(skew, [round(y-x, 3) for x, y in zip(a, b, strict=True)])
                self.assertTrue(all(abs(d) < period/2 for d in a+b))
            first, last = track["skew_ps"][0], track["skew_ps"][-1]
            self.assertTrue(all(abs(y) < abs(x) for x, y in zip(first, last, strict=True)))


if __name__ == "__main__":
    unittest.main()
