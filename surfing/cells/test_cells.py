"""Check the two-rail truth tables, sampled timing and malformed pulses offline."""

from hashlib import sha256
from itertools import product
import json
import unittest

import characterize as cells


class Measurements(unittest.TestCase):
    def test_pulse_selection(self):
        c = cells.CORNERS["tt"]
        rows = [[t*1e-12, yt, 0, 1.8, 1.8, 1.8, 1.8] for t, yt in
                [(0, 0), (20, 1.8), (200, 1.8), (220, 0), (300, 0)]]
        self.assertEqual(cells.measure(rows, True, 0, c)[:2], (10, 200))
        self.assertIsNone(cells.measure(rows, False, 0, c))
        self.assertIsNone(cells.measure(rows, True, 15, c))
        rows[2][2] = 0.91
        self.assertIsNone(cells.measure(rows, True, 0, c))

    def test_logic(self):
        truth = {"sxor": "0110", "sand": "0001", "sbuf": "01", "smaj": "00010111"}
        for op, n in cells.ARITY.items():
            results = (cells.output(op, "".join(p)) for p in product("01", repeat=n))
            self.assertEqual("".join(str(int(b)) for b in results), truth[op])

    def test_saved_curves(self):
        for name, c in cells.CORNERS.items():
            result = json.loads((cells.HERE / f"{name}.json").read_text())
            self.assertEqual(result["corner"], name)
            self.assertEqual((result["supply_v"], result["temperature_c"]), (c.volts, c.temp))
            self.assertEqual(result["model_revision"], cells.sweep.REV)
            self.assertTrue("dual.spice" in result["source_sha256"])
            for path, digest in result["source_sha256"].items():
                self.assertEqual(sha256((cells.HERE / path).read_bytes()).hexdigest(), digest)
            rows = result["cells"]
            expected = {(op, "".join(p), f) for op, n in cells.ARITY.items()
                        for p in product("01", repeat=n) for f in (1, 2)}
            actual = [(r["op"], r["pattern"], r["fanout"]) for r in rows]
            self.assertCountEqual(actual, expected)
            for r in rows:
                delays, x = r["delay_ps"], r["phase_ps"]
                self.assertEqual(r["load_ff"], 1 + 5*r["fanout"])
                self.assertEqual(x, [round(p*c.fast/100) for p in cells.PHASE_PCT])
                self.assertEqual(len(x), len(delays))
                self.assertEqual(len(x), len(r["width_ps"]))
                self.assertGreater(min(delays), 0)
                self.assertGreater(r["unassisted_ps"], min(delays))
                self.assertLess(abs(delays[0]-r["unassisted_ps"]), 0.5)
                self.assertLess(abs(delays[-1]-r["unassisted_ps"]), 0.5)
                self.assertTrue(0 < min(r["width_ps"]) <= max(r["width_ps"]) < r["recovery_ps"])
                self.assertLess(r["wrong_peak_fraction"], 0.5)
                self.assertTrue(0 <= r["min_overlap_ps"] < c.width)
                self.assertEqual(r["op"] == "sbuf", r["min_overlap_ps"] == 0)
                self.assertEqual(r["width_pass"], [True]*7)
                arrival = [a+b for a, b in zip(x, delays)]
                self.assertTrue(all(a < b for a, b in zip(arrival, arrival[1:])))
            # One common fast step fails across the two load classes.
            assisted = min(map(max, zip(*(r["delay_ps"] for r in rows))))
            self.assertGreater(assisted, min(r["unassisted_ps"] for r in rows))


if __name__ == "__main__":
    unittest.main()
