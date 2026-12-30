"""Check the paired perturbations and archived measurements without ngspice."""

import json
from pathlib import Path
import re
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from surfing.review import adder, corners, phase, replay


class Controls(unittest.TestCase):
    def test_exact_perturbation(self):
        for name, rev in (("dot4", "v1"), ("dot4", "v1b"), ("tile", "grouped")):
            for mode in (("on",) if name == "tile" else ("on", "off")):
                nominal = phase.experiment(name, rev, "tt", mode)
                if name == "tile":
                    nominal = phase.symmetric_tile(nominal)
                loaded = phase.experiment(name, rev, "tt", mode+"_loaded")
                changes = [(a, b) for a, b in zip(nominal["deck"].splitlines(),
                                                   loaded["deck"].splitlines(), strict=True)
                           if a != b]
                self.assertEqual(len(changes), 16)
                for a, b in changes:
                    self.assertEqual(b, a.removesuffix(" 1f")+" 21f")
                gates = len(nominal["graph"]["nodes"])
                self.assertEqual(nominal["deck"].count("Cpadf"), gates if mode == "off" else 0)
                self.assertEqual(nominal["deck"].count("Xtx"), 32 if name == "dot4" else 64)

    def test_tile_controls(self):
        routes = phase.paths("tile")
        base = set(routes[0][0])
        self.assertEqual(base, {0, 4, 8, 12, 32, 36, 40, 44})
        self.assertEqual([len(base.intersection(r[0])) for r in routes], [8, 4, 4, 0])
        for word in phase.paired_words():
            packed = phase.run.graph.reference("tile", word)
            self.assertEqual(len({(packed >> i) & 1023 for i in range(0, 40, 10)}), 1)

    def test_grounded_tile_changes_only_local_assistance(self):
        on = phase.experiment("tile", "grouped", "tt", "on_loaded")
        off = phase.experiment("tile", "grouped", "tt", "off_loaded")
        expected = []
        for line in on["deck"].splitlines():
            gate = re.match(r"^Xg(\d+) ", line)
            if gate:
                pin = "f" + gate[1]
                expected.append(f"Cpad{pin} {pin} 0 3f")
                line = line.replace(f" {pin} ", " 0 ")
            expected.append(line)
        self.assertEqual(expected, off["deck"].splitlines())

    def test_crossing_brackets_allow_either_order(self):
        a = replay.crossings([0, 5], [0, 4], 3)
        b = replay.crossings([0, 5], [2, 8], 3)
        self.assertEqual(replay.bracket(a, b), [(-5, 5)])

    def test_paired_tile_samples(self):
        report = json.loads((HERE / "phase_tile_grouped.json").read_text())
        samples = json.loads((HERE / "tile_samples.json").read_text())
        on, off = [replay.replay(samples[mode], report, mode) for mode in replay.MODES]
        self.assertEqual(on["tx"], off["tx"])
        self.assertLess(max(map(abs, on["result"])), on["tx"][0])
        self.assertGreater(off["result"][0], off["tx"][1])
        self.assertEqual(report["cases"]["off_loaded"]["failure"]["wrong_rails"]["1982"], [])
        self.assertEqual(report["summary"]["nominal_pair"][0]["result_fs"], [0, 0])
        samples["on_loaded"]["voltage_uv"]["q0"] = [0]*len(samples["on_loaded"]["time_fs"])
        with self.assertRaises(ValueError):
            replay.replay(samples["on_loaded"], report, "on_loaded")

    def test_no_phase_wrapping(self):
        self.assertEqual(phase.diff([180, 350], [1290, 330]), (1110, -20, 1130))

    def test_nominal_corners(self):
        data = json.loads((HERE / "corners.json").read_text())
        expected = {"tt": (34, 40), "ff": (38, 38), "ss": (2, 40),
                    "v1b_tt": (11, 60), "repair_ff": (0, 40),
                    "witness_tt": (60, 78), "tapered_ff": (21, 60),
                    "witness_repair_tt": (0, 80), "repair_ff_600": (0, 40)}
        self.assertEqual(set(expected), set(data))
        for key, (before, count) in expected.items():
            path = phase.run.HERE / f"{corners.RUNS[key]}.json"
            archive = json.loads(path.read_text())
            early = corners.compare(data[key], archive)[0]
            self.assertEqual((early["before"], early["events"]), (before, count))
            if "output8_inputs" in data[key]:
                timings = corners.xor_timing(data[key], archive)
                for j in ((2, 6) if key.startswith("witness") else (1, 3)):
                    self.assertEqual(timings[j]["fast10_minus_close_ps"] < 0, key != "ff")
        ff = json.loads((phase.run.HERE / "dot4_ff.json").read_text())
        data["ff"]["output8_peak_v"]["t474"][1] = 1.95
        with self.assertRaisesRegex(ValueError, "peak"):
            corners.compare(data["ff"], ff)

    def test_equal_predecessors(self):
        report = json.loads((HERE / "adder.json").read_text())
        adder.check(report)
        for corner in report["runs"]:
            config = adder.arguments(corner, True)
            early, late = adder.PAIR
            shifts = config["shifts"]
            self.assertEqual(shifts[early-2:early], shifts[late-2:late])
            self.assertLess(shifts[early], 0)
            self.assertEqual(shifts[early], -shifts[late])
        report["runs"]["tt"]["off"]["input_rise_ps"][1][0] += 2
        with self.assertRaises(ValueError):
            adder.check(report)

    def test_archives(self):
        paths = sorted(HERE.glob("phase_*.json"))
        self.assertIn(HERE / "phase_dot4_v1.json", paths)
        self.assertIn(HERE / "phase_dot4_v1b.json", paths)
        for path in paths:
            report = json.loads(path.read_text())
            phase.check(report)
            pin = str(report["paths"][0][-1][0])
            report["cases"]["on_loaded"]["rows"][pin][0][4] ^= 1
            with self.assertRaisesRegex(ValueError, "invalid event"):
                phase.check(report)

    def test_failed_control_outside_the_selected_path(self):
        report = json.loads((HERE / "phase_dot4_v1.json").read_text())
        control = report["cases"]["off"]
        self.assertEqual([q["word"] for q in control["q"]], [0, 516, 333, 283])
        control["failure"]["wrong_rails"]["475"] = [0, 1]
        with self.assertRaisesRegex(ValueError, "failed pulse"):
            phase.check(report)


if __name__ == "__main__":
    unittest.main()
