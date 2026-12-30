"""Check gate export, the observation window and the relay energy split without EDA tools."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from int8 import power


class PowerTest(unittest.TestCase):
    def test_gate_latency(self):
        with TemporaryDirectory() as tmp:
            route = Path(tmp)
            timing = route / "timing.json"
            timing.write_text("{}")
            self.assertEqual(power.route_latency(route), 5)
            self.assertEqual(power.route_shape(route), (5, 32))
            timing.write_text(json.dumps({"latency": 12}))
            latency = power.route_latency(route)
            bench = power.bench("sliced", 3000, {}, {}, latency)
            self.assertIn("Latency = 12;", bench)
            self.assertIn("#(0.90 * period_ps);", bench)
            self.assertIn("i < Words + Latency", bench)
            self.assertIn("wire [127:0] sums;", bench)
            timing.write_text(json.dumps({"latency": 17, "acc_bits": 24}))
            self.assertEqual(power.route_shape(route), (17, 24))
            bench = power.bench("narrow", 3000, {}, {}, *power.route_shape(route))
            self.assertIn("Latency = 17;", bench)
            self.assertIn("wire [95:0] sums;", bench)
            self.assertIn("logic [127:0] vectors", bench)
            self.assertIn("vectors[i-Latency][127:32]", bench)
            self.assertIn("if (i == 27) ready = 1;", bench)
            for invalid in (0, 16, 12.5, True):
                timing.write_text(json.dumps({"latency": invalid}))
                with self.assertRaisesRegex(ValueError, "latency"):
                    power.route_latency(route)
            for invalid in (16, 24.0, True):
                timing.write_text(json.dumps({"acc_bits": invalid}))
                with self.assertRaisesRegex(ValueError, "acc_bits"):
                    power.route_shape(route)

    def test_narrow_vectors(self):
        words = power.vectors(24)
        self.assertEqual(len(words), 628 * 16)
        # K = 16 fits in 24 signed bits. Drop one sign byte per lane
        # from the 32-bit reference and preserve all four operand bytes.
        for narrow, wide in zip(words, power.vectors()):
            self.assertEqual(narrow, wide[2:8] + wide[10:16] + wide[18:24] + wide[26:])
        results = power.expected_results(words, 17)
        self.assertEqual(len(results), 628)
        self.assertEqual(results[0], f"32 {words[15][:24]}")
        self.assertEqual(results[-1], f"10064 {words[-1][:24]}")

    def test_window(self):
        # A clock with an odd period also exercises half-cycle drives at 1 fs.
        for period, latency, start_milliperiods, first in (
                (7801, 5, 29950, 21), (3001, 12, 36950, 28), (3001, 17, 36950, 28)):
            with self.subTest(latency=latency):
                self.check_window(period, latency, start_milliperiods, first)

    def check_window(self, period, latency, start_milliperiods, first):
        duration = period * power.CYCLES * 1000
        start = start_milliperiods * period + 1
        rows = [f"window_fs {start} {start + duration}",
                f"clk {2*power.CYCLES} {duration//2} {power.CYCLES}",
                "rst 0 0 0", f"in_valid 0 {duration} 0"]
        for pin in ("in_first", "in_last"):
            rows.append(f"{pin} {power.CYCLES//8} {duration//16} {power.CYCLES//16}")
        words = [int(w[-8:], 16) for w in power.vectors()][first:first+power.CYCLES+1]
        for bit in range(32):
            port = "a" if bit < 16 else "b"
            levels = [(word >> bit) & 1 for word in words]
            count = sum(x != y for x, y in zip(levels, levels[1:]))
            rises = sum(y > x for x, y in zip(levels, levels[1:]))
            high = (sum(levels[:-1]) * period * 1000 +
                    (levels[-1] - levels[0]) * (450 * period + 1))
            rows.append(f"{port}[{bit%16}] {count} {high} {rises}")
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "power.log"
            path.write_text("\n".join(rows))
            measured, _ = power.read_activity(path.parent, {}, {}, period, latency)
            self.assertEqual(measured["clk"], (2*power.CYCLES, .5))
            if latency != 5:
                with self.assertRaisesRegex(ValueError, "window"):
                    power.read_activity(path.parent, {}, {}, period)
            rows[0] = f"window_fs {start+1} {start+duration+1}"
            path.write_text("\n".join(rows))
            with self.assertRaisesRegex(ValueError, "window"):
                power.read_activity(path.parent, {}, {}, period, latency)

    def test_relay_charge_at_window_boundary(self):
        # An unpaired rise contributes a full intrinsic charge but only
        # half a cycle of switching in the OpenSTA output model.
        plan = dict(stages=[dict(relays=[dict(name="r", x_load_ff=10)])],
                    phases_ps=[100], eval_ps=[300], widths_ps=[800])
        rises = power.CYCLES // 2
        with TemporaryDirectory() as tmp:
            (Path(tmp) / "caps.tsv").write_text("r/X 1e-14\n")
            energy = power.relay_energy(Path(tmp), plan, {"r/X": (2*rises-1, .5)}, {"r/X": rises})
        self.assertAlmostEqual(energy["relay_intrinsic_pj"], .5 * (1.7 + 1.07 * 1.55 / .65) * 1.8**2 / 1000)
        self.assertAlmostEqual(energy["relay_bias_pj"], .038 * 1.8 * 500 / 1000)
        self.assertAlmostEqual(energy["relay_x_switching_pj"], 10 * 1.8**2 * (2*rises-1) / (2000*power.CYCLES))


if __name__ == "__main__":
    unittest.main()
