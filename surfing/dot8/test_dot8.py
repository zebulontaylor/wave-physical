"""Exercise the connected command, capture and pulse contracts from compact records."""

import unittest
from bisect import bisect_right
from copy import deepcopy

from surfing.dot8 import bench, verify, waveform
from surfing.dot8.bench import FIRST, HERE, PERIOD, reg


class Dot8Test(unittest.TestCase):
    def setUp(self):
        self.row = reg.read(HERE / "cpu.json")

    def reject(self, path, value, reason):
        row = deepcopy(self.row)
        obj = row
        for key in path[:-1]:
            obj = obj[key]
        obj[path[-1]] = value
        with self.assertRaisesRegex(ValueError, reason):
            verify.check_results(row)

    def test_word_order(self):
        self.assertEqual(bench.halves(bench.PATTERNS["cpu"][0]), [0x5678BA91, 0x1234FEDC])
        self.assertEqual([r["observed"] for r in self.row["reads"]], [[186, 130], [900, 900]])
        self.assertTrue(verify.check_results(self.row))
        self.reject(["pins", 0, "words", 0], 0xBA915678, "lane order")
        self.reject(["source", "words", 2], 0, "source")

    def test_cpu_drive(self):
        controls = bench.stimulus(bench.PATTERNS["cpu"])
        self.assertEqual(controls[0], "Vreset reset 0 PWL(0 1.8 160p 1.8 240p 0)")
        self.assertEqual(controls[2], "Vrequest request 0 PWL(0 0 360p 0 440p 1.8 12760p 1.8 12840p 0)")
        self.assertEqual(len(controls), 67)
        self.reject(["bursts", "cpu", "rise_ps", 1], FIRST + PERIOD + 1, "CPU edges")
        self.reject(["bursts", "source", "fall_ps"], [], "clock count")

    def test_partial_age(self):
        pin = ["pins", 0, "bits", 3]
        bit = self.row["pins"][0]["bits"][3]
        self.reject(pin + [0], bit[2], "local capture edge")
        self.reject(pin + [1], bit[1] - 640, "local capture edge")
        self.reject(pin + [6], 0, "partial readout")
        self.reject(pin + [8], FIRST + PERIOD, "sample outside")
        self.reject(pin + [9], 1, "partial readout")

    def test_voltage_and_data_guards(self):
        self.reject(["return_levels", 1, "high_min_mv"], 1619, "outside 10/90")
        self.reject(["idle_excursions", "min_tx_v"], 1.6, "idle select")
        self.reject(["banks", "shadow", "budget_ps", "setup"], 0, "stale guard")
        self.reject(["tx_lead", 3], 3203.759, "TX witness")
        self.reject(["energy", "root_intervals_pj", 1], 0, "energy accounting")

    def test_arithmetic_and_overlap(self):
        self.reject(["arithmetic", "quality", "gates", "observed_rises"], 2419, "pulse verdict")
        self.reject(["arithmetic", "quality", "logic_inputs", "max_reset", "volts"], 0.19, "pulse verdict")
        self.reject(["arithmetic", "useful_handoffs", 1, "products", "before_first_rx"], 63, "second wave")
        self.reject(["arithmetic", "useful_handoffs", 0, "live", "witness", "fall_ps"], 3400, "overlap")

    def test_probes(self):
        for p, load in zip(reg.read(HERE / "trim.json"), (14.41, 9.41), strict=True):
            spef = self.row["annotation"]["spef_sha256"]
            verify.check_probe(p, load, spef)
            with self.assertRaisesRegex(ValueError, "probe margin"):
                verify.check_probe(dict(p, tx_lead_slack_ps_bit=[-1, 0]), load, spef)

    def test_select_trim(self):
        new = reg.read(HERE / "cpu_trim.json")
        self.assertTrue(verify.check_results(new))
        self.assertEqual([self.row["select_ff"], new["select_ff"]], [14.41, 9.41])
        for key in ("reads", "slots", "hardware", "annotation", "includes_sha256", "source"):
            self.assertEqual(self.row[key], new[key])
        old_latch = self.row["banks"]["latch"]["slack_ps"]
        new_latch = new["banks"]["latch"]["slack_ps"]
        self.assertLess(old_latch["tx_pre"], new_latch["tx_pre"])
        self.assertGreater(old_latch["tx_post"], new_latch["tx_post"])
        self.assertGreater(min(new_latch.values()), min(old_latch.values()))

    def test_chart(self):
        verify.check_plot(self.row)
        points = list(enumerate([0, 0, 6, 5, 0, 0, 890, 1796, 1800, 1797, 1800]))
        data = waveform.reduce_points(points)
        times = [t for t, _ in data]
        self.assertLess(len(data), len(points))
        for t, actual in points[:-1]:
            k = bisect_right(times, t)
            (a, x), (b, y) = data[k - 1 : k + 1]
            estimated = x + (y - x) * (t - a) / (b - a)
            self.assertLessEqual(abs(actual - estimated), 5)

    def test_overlapping_vectors(self):
        joint = reg.read(HERE / "waveform.json")["overlap"]
        result = waveform.check_overlap(self.row, joint)
        self.assertEqual(result["level_1"], "0x1111222033034400")
        self.assertEqual(result["level_6"], "0x1069")
        self.assertEqual(result["common_ps"], [3722.5, 3787.5])
        pin = joint["pins"]["67"]
        pin[0], pin[1] = pin[1], pin[0]
        with self.assertRaisesRegex(ValueError, "wrong level 1 rail"):
            waveform.check_overlap(self.row, joint)


if __name__ == "__main__":
    unittest.main()
