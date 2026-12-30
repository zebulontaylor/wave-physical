"""Exercise the clock comparisons without EDA tools or transistor models."""

import json
import unittest

from budget import HERE, error_fs, load, margins
from nldm import OutsideTable, Table
from ring import PATHS, widths


class ModelTests(unittest.TestCase):
    def test_bilinear_and_limits(self):
        table = Table([5, 15], [2, 6], [[0, 8], [10, 22]])
        self.assertEqual(table(10, 4), 10)
        self.assertEqual(table(15, 6), 22)
        self.assertRaises(OutsideTable, table, 4.9, 3)
        self.assertRaises(OutsideTable, table, 10, 6.1)

    def test_periodic_duty(self):
        class CellModel:
            def stage(self, pin, sinks, wire_ff):
                inv = pin != "and2_1.B"

                def step(edge, slew):
                    edge ^= inv
                    return edge, 30 + edge, 20 + 5 * edge

                return step

        # A falling ring input takes 20 + 25 ps to return high.
        # In the three inverters to the output, rise takes 5 ps longer.
        high, low, rise, fall = widths(CellModel(), ["and2_1.B"])
        self.assertEqual((high, low, rise, fall), (40, 50, 31, 30))
        self.assertRaises(ValueError, widths, CellModel(), ["clkinv_2.A"])

    def test_error_rounds_up(self):
        self.assertEqual(error_fs(2_000_000), 7000)
        self.assertEqual(error_fs(2_000_001), 8000)

    def test_guarded_burst(self):
        _, rows = load()
        self.assertEqual(sum(row["in_range"] for row in rows.values()), 14)
        row = dict(rows["ff_n40C_1v95"], capture_latency_fs=440534,
                   pulse_fs={"high": 362944, "low": 191104})
        pairs = [(0, 1200000), (2100000, 3300000), (4200000, 5400000)]
        result = margins(row, pairs)
        self.assertTrue(result["passed"])
        self.assertEqual(result["slack_fs"]["hold"], 160000)
        self.assertEqual(result["slack_fs"]["setup"], 467000)
        self.assertEqual(result["slack_fs"]["launch_hold"], 735328)

    def test_pulse_or_next_launch_can_fail_alone(self):
        _, rows = load()
        row = dict(rows["ff_n40C_1v95"], capture_latency_fs=440534,
                   pulse_fs={"high": 362944, "low": 191104})
        for h, key in ((440000, "launch_hold"), (1930000, "low")):
            pairs = [(p, p+h) for p in (0, 2100000, 4200000)]
            result = margins(row, pairs)
            self.assertFalse(result["passed"])
            self.assertEqual([k for k, v in result["slack_fs"].items() if v < 0], [key])
        self.assertRaises(ValueError, margins, row, [(1, 3), (3, 4), (5, 6)])


class ArchivedResults(unittest.TestCase):
    def setUp(self):
        self.manifest, self.rows = load()
        self.data = json.loads((HERE / "predictions.json").read_text())

    def test_predictions(self):
        from hashlib import sha256
        from budget import INPUTS, MANIFEST
        for path, field in ((INPUTS, "tile_sha256"), (MANIFEST, "libraries_sha256")):
            self.assertEqual(sha256(path.read_bytes()).hexdigest(), self.data[field])
        layout = self.data["layout"]
        for name in ("layout.tcl", "ring.v"):
            self.assertEqual(sha256((HERE / name).read_bytes()).hexdigest(), layout["sha256"][name])
        self.assertEqual((layout["cells"], len(layout["caps_ff"]), layout["area_um2"]), (30, 32, 146))
        self.assertEqual(self.data["corners"].keys(), self.rows.keys())
        self.assertEqual(self.data["selection"]["path"], PATHS["held"])
        self.assertEqual(set(self.data["selection"]["selection_points"]),
                         {k for k, v in self.manifest.items() if v["anchor"]})
        misses = {"held": set(), "fixed": set()}
        for name, entry in self.data["corners"].items():
            row = dict(self.rows[name], pulse_fs=entry["pulse_fs"], capture_latency_fs=entry["capture_latency_fs"])
            self.assertEqual((2 * max(row["pulse_fs"].values()) + 999) // 1000, row["pulse_min_period_ps"])
            for style, result in entry["estimates"].items():
                h, period = result["high_fs"], result["period_fs"]
                self.assertEqual(h + result["low_fs"], period)
                replay = margins(row, [(t, t+h) for t in (0, period, 2*period)])
                for key in ("passed", "slack_fs"):
                    self.assertEqual(replay[key], result[key])
                if row["in_range"] and not replay["passed"]:
                    misses[style].add(name)
        self.assertFalse(misses["held"])
        self.assertEqual(misses["fixed"], {"ff_n40C_1v56", "ss_n40C_1v40", "ss_n40C_1v44", "ss_n40C_1v60"})

    def test_clock_edges(self):
        for name in ("ff_n40C_1v56", "ss_n40C_1v40"):
            case = json.loads((HERE / (name + ".json")).read_text())
            burst, row = case["burst"], case["timing"]
            self.assertEqual((burst["corner"], burst["style"]), (name, "fixed"))
            self.assertEqual(row["lib_sha256"], self.manifest[name]["sha256"])
            self.assertEqual(margins(row, burst["gated_fs"]), case["result"])
            self.assertTrue(case["result"]["passed"])
            self.assertFalse(self.data["corners"][name]["estimates"]["fixed"]["passed"])
            raw = burst["raw"]
            self.assertEqual(len(set(raw["pulses"].values())) == 1, raw["full_swing"])
            self.assertEqual(raw["full_swing"], name.startswith("ff"))
        held = json.loads((HERE / "held_ff.json").read_text())
        row = dict(self.rows[held["corner"]], **self.data["corners"][held["corner"]])
        self.assertLess(margins(row, held["gated_fs"])["slack_fs"]["setup"], 0)
