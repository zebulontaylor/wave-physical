"""Exercise waveform rejection, selector storage and measured timing bounds."""

from copy import deepcopy
import unittest

import measure
import screen
import source


class ClockTests(unittest.TestCase):
    def setUp(self):
        self.ss = screen.autotune.read(source.HERE/"ss.json")

    def test_tap_parity(self):
        for invalid in ((1, 2, 4), (0, 2, 4), (2, 2, 4), (2, 6, 4)):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                source.source(invalid)
        self.assertEqual(screen.inventory(source.TAPS)["sites"], 176)
        self.assertEqual(screen.inventory(source.SHORT)["sites"], 152)

    def test_voltage_crossings(self):
        pairs, slew = measure.pulses([0, 100, 200], [0, 1, 0], 1)
        self.assertEqual(pairs, [[50_000, 150_000]])
        self.assertEqual(slew, [80_000, 80_000])
        for values in ([0, .8, 0], [0, .4, 0], [0, 1, .3, 1, 0], [0, 1]):
            with self.subTest(values=values), self.assertRaises(ValueError):
                measure.pulses(list(range(len(values))), values, 1)

    def test_nonuniform_periods(self):
        out = screen.metrics([[1, 6], [11, 17], [25, 31], [36, 42]])
        self.assertEqual(out["period_fs"], [10, 14])
        self.assertEqual(out["shortest_pair_fs"], 24)
        self.assertEqual(out["low_fs"], [5, 8])
        self.assertEqual(out["high_fs"], [5, 6])

    def test_readback(self):
        t = [0, 1, 2, 3]
        data = {k: [v]*4 for k, v in self.ss["readback"].items()}
        self.assertEqual(measure.readback(t, data, 1, 1000, 3000, 3), self.ss["readback"])
        data["q1"][2] = .85
        with self.assertRaises(ValueError):
            measure.readback(t, data, 1, 1000, 3000, 3)

    def test_control_and_edges(self):
        for key in ("raw_fs", "gated_fs", "write_close_fs", "readback", "stop_fs", "code"):
            row = deepcopy(self.ss)
            if key in ("raw_fs", "gated_fs"):
                del row[key][8]
            elif key == "readback":
                row[key]["q0"] = 0
            else:
                row[key] += 1
            with self.subTest(field=key), self.assertRaises(ValueError):
                screen.check_record(row, "ss", "nominal")

    def test_reject_code(self):
        self.ss.update(code=0, readback=dict.fromkeys(self.ss["readback"], 0))
        with self.assertRaises(ValueError):
            screen.screen(self.ss)
        self.ss.update(raw_fs=[], gated_fs=[])
        self.assertEqual(screen.screen(self.ss), {"parked": True})

    def test_bad_hold(self):
        row = self.ss
        for key in ("raw_fs", "gated_fs"):
            row[key] = [[round(r*1.06), round(f*1.06)] for r, f in row[key]]
        row["enable_fs"][0][1] += 100_000_000
        out = screen.screen(row)
        self.assertLess(out["slack_fs"]["hold"], 0)
        self.assertFalse(out["passed"])

    def test_report(self):
        result = screen.summarize(source.HERE)
        self.assertEqual(result, screen.autotune.read(source.HERE/"results.json"))
        self.assertEqual(result["common_codes"], [1, 2, 3])
        self.assertLess(result["corners"]["ss"]["drop"]["slack_fs"]["hold"], 0)
        self.assertLess(result["corners"]["ss"]["raise"]["slack_fs"]["setup"], 0)

    def test_adjusted(self):
        folder = source.HERE/"adjusted"
        result = screen.summarize(folder, adjusted=True)
        self.assertEqual(result, screen.autotune.read(folder/"results.json"))
        ff = result["corners"]["ff"]["adjusted"]
        self.assertEqual(ff["gated"]["period_fs"][0], 1_889_134)
        self.assertEqual(ff["slack_fs"]["setup"], 132_535)


if __name__ == "__main__":
    unittest.main()
