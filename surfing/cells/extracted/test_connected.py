"""Check the extracted adder decks, layout inventory and crossing summaries."""

from hashlib import sha256
import json
import unittest

import connected
from surfing.arithmetic import add2


class ExtractedAdder(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((connected.HERE / "results.json").read_text())

    def test_cells_and_area(self):
        layout = json.loads((connected.SURF / "layout/results.json").read_text())
        cells = {c["spice_name"]: c for c in layout["cells"].values()}
        for use_footer, count, area in [(False, 500, 1521.4592), (True, 502, 1526.464)]:
            body, _, _ = connected.make_deck(footer=use_footer)
            inst = [line.split()[-1] for line in body.splitlines() if line.startswith("X")]
            self.assertEqual(inst.count("surf_tx"), 4)
            self.assertEqual(inst.count("surf_rx"), 3)
            self.assertEqual(inst.count("surf_tap_240"), 4)
            self.assertEqual(inst.count("inv_080"), 12)
            self.assertEqual(inst.count("inv_070"), 4)
            self.assertEqual(sum(cells[n]["drawn_fets"] for n in inst), count)
            self.assertAlmostEqual(sum(cells[n]["area_um2"] for n in inst), area)

    def test_assist_control(self):
        settings = dict(offset_mv=-50)
        body, _, _ = connected.make_deck(**settings, assisted=False)
        self.assertEqual(body.count("delvto="), 18)
        self.assertNotIn("delvto=", body.split(".subckt surf_tx")[0])
        self.assertNotIn("delvto=", body.split(".subckt surf_rx")[1])
        for line in body.splitlines():
            if "delvto=" in line:
                self.assertTrue(line.endswith("delvto=50m" if "__pfet_" in line else "delvto=-50m"))
            if line.startswith("Xtx"):
                self.assertEqual(line.split()[2], "f0")
            if line.startswith("X") and line.split()[-1] in ("sand", "sxor", "sbuf", "smaj"):
                self.assertEqual(line.split()[-5], "0")

    def test_crossings_and_results(self):
        cases = dict(connected.trials())
        self.assertEqual(cases.keys(), self.data.keys())
        for key, row in self.data.items():
            with self.subTest(key=key):
                self.assertEqual(row["settings"], cases[key])
                body, _, args = connected.make_deck(**cases[key])
                self.assertEqual(row["deck_sha256"], sha256(body.encode()).hexdigest())
                expected = [(word & 3) + (word >> 2) for word in args["words"]]
                supply = add2.PVT[args["corner"]][0]
                errors = sum(a != b for a, b in zip(row["sampled_words"], expected, strict=True))
                self.assertEqual(errors, 5 if key == "tt_350" else 0)
                if key in connected.EXPECTED_FAILURES:
                    self.assertTrue(row["failure"].startswith(connected.EXPECTED_FAILURES[key]))
                    self.assertLess(row["min_guard_swing_v"], .9*supply)
                    continue
                self.assertNotIn("failure", row)
                self.assertEqual(row["output_words"], expected)
                self.assertEqual(row["q_min_swing_v"], row["min_guard_swing_v"])
                self.assertGreaterEqual(row["q_min_swing_v"], .9*supply)
                self.assertEqual(row["q_sample_ps"], 2*args["period"])
                self.assertEqual(row["q_guard_ps"], 20)
                self.assertLess(*row["window_ps"])
                self.assertEqual(row["overlap_ps"], connected.intersection(row, ["lo", "cy"]))
                self.assertEqual(row["input_overlap_ps"], connected.intersection(row, add2.INPUTS))
                if key in ("tt_400", "ss"):
                    self.assertGreater(row["input_overlap_ps"], 47)
                    self.assertEqual(row["overlap_ps"], 0)
                self.assertEqual(len(row["rise_ps"]), 19)
                for node, times in row["rise_ps"].items():
                    self.assertEqual(len(times), len(expected), node)
                    self.assertGreater(min(times), 0)

    def test_phase_response(self):
        for mode in ("on", "off"):
            normal = connected.spread(self.data, mode, False)
            fine = connected.spread(self.data, mode, True)
            for a, b in zip(normal, fine, strict=True):
                self.assertAlmostEqual(a, b, delta=.5)
            for values in (normal, fine):
                if mode == "on":
                    self.assertLess(values[-1], values[0]/2)
                else:
                    self.assertGreater(values[-1], values[0])


if __name__ == "__main__":
    unittest.main()
