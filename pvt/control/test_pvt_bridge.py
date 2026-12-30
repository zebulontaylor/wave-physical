import unittest

from analyze import HERE, MANIFEST, ROOT, STRESS, digest, read, report
from bridge import PRESETS, TABLES, TOP, budget, summarize


class BridgeTest(unittest.TestCase):
    def test_short_period_and_half_period(self):
        row = dict(data_floor_ps=2092, hold_slack_ps=1, pulse_floor_ps=2086,
                   late_output_ps=1023, inputs={"rst": {"setup_ps": 1043, "hold_ps": -1}})
        # At 2100 ps, 1000 ppm rounds up to 3 ps per cycle or 2 ps per half.
        actual = budget(row, 2100)
        for key in ("setup_ps", "pulse_ps", "gate_budget_ps", "reset_ps"):
            self.assertEqual(actual[key], 0)
        self.assertEqual(actual["hold_ps"], 1)
        self.assertEqual(budget(row, 2098)["gate_budget_ps"], -1)

    def test_route_and_inputs(self):
        data = read(HERE / "bridge.json")
        original = read(ROOT / "clock/results.json")[TOP]
        self.assertEqual(data["rtl_sha256"], digest(report.RTL))
        for name in ("routed.v", "routed.spef"):
            self.assertEqual(data["sha256"][name], original["sha256"][name])
        for path in (MANIFEST, HERE / "bridge.tcl", HERE / "limits.tcl", ROOT / "clock/measure.tcl",
                     *(TABLES / name for name in PRESETS)):
            self.assertEqual(data["inputs"][path.name], digest(path))
        self.assertEqual(data["area_um2"], original["area_um2"])
        self.assertEqual(data["proof"]["registers"], 5)
        self.assertTrue(data["proof"]["routed"] and data["proof"]["equivalent"])

    def test_bridge_meets_each_table(self):
        corners = read(HERE / "bridge.json")["corners"]
        libs = read(MANIFEST)["corners"]
        supported = {c for c in libs if libs[c]["in_range"]}
        self.assertEqual(corners.keys(), libs.keys())
        for c, entries in corners.items():
            self.assertEqual(set(entries), set(map(str, STRESS)))
            for row in entries.values():
                self.assertFalse(row["electrical_violations"])
                self.assertGreaterEqual(min(row["slew"][1], row["capacitance"][1]), 0)
                self.assertEqual(row["pulse_checks"], 10)
                # Both excluded controls use only the parked clock.
                self.assertGreaterEqual(min(budget(row, 10000).values()), 0)
        designs = {"tile_cm3100", "tile_r3", "binary_dot"}
        for names in (PRESETS, [f"mixed4r/{design}.json" for design in designs]):
            tables = summarize(corners, names)
            self.assertEqual(tables.keys(), designs)
            for design, by_corner in tables.items():
                self.assertEqual(by_corner.keys(), supported)
                for corner, rows in by_corner.items():
                    for row in rows.values():
                        self.assertGreaterEqual(min(row.values()), 0, (design, corner, row))
