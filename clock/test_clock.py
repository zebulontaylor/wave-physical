import json
from pathlib import Path
import tempfile
import unittest

import report


class ControllerTiming(unittest.TestCase):
    def test_registered_reset_and_asynchronous_status(self):
        def flop(d, q):
            return dict(type=report.PREFIX + "dfxtp_1", connections=dict(D=[d], Q=[q], CLK=[1]))

        def gate(a, b, y):
            return dict(type=report.PREFIX + "nor2_1", connections=dict(A=[a], B=[b], Y=[y]),
                        port_directions=dict(A="input", B="input", Y="output"))

        module = dict(ports=dict(tile_clk=dict(direction="input", bits=[1]),
                                 run=dict(direction="input", bits=[2]),
                                 rst=dict(direction="input", bits=[3]),
                                 drained=dict(direction="output", bits=[7])),
                      cells=dict(a=gate(2, 3, 4), first=flop(4, 5), b=gate(5, 3, 6), last=flop(6, 7)))
        clocks, expected = report.inventory(module, "wave_clock_bridge")
        self.assertEqual(clocks, {"first/CLK", "last/CLK"})
        self.assertEqual(expected, {"reg": {"last/D"}, "rst": {"first/D", "last/D"}, "out": {"drained"}})
        module["cells"]["b"] = gate(5, 2, 6)
        with self.assertRaisesRegex(ValueError, "first-stage"):
            report.inventory(module, "wave_clock_bridge")

    def test_pin_windows_are_rounded_inward(self):
        groups = {"reg": {"q/D"}, "out": {"probe"}, "rst": {"q/D"}}
        slacks = {"reg": (45.9, 9800.7), "out": (135.8, 9799.9), "rst": (-135.2, 10004.9)}
        lines = ["group\tpin\tsense\tedge\tslack_ps"]
        for group, (pin,) in groups.items():
            for sense, slack in zip(("min", "max"), slacks[group]):
                for edge in ("rise", "fall"):
                    lines.append(f"{group}\t{pin}\t{sense}\t{edge}\t{slack}")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "paths.tsv"
            path.write_text("\n".join(lines))
            self.assertEqual(report.summarize(path, groups),
                             dict(data_floor_ps=220, hold_slack_ps=25,
                                  inputs={"rst": dict(hold_ps=156, setup_ps=16)},
                                  outputs={"probe": dict(early_ps=135, late_ps=201)}))
            for invalid in (lines[:-1], lines + [lines[-1]]):
                path.write_text("\n".join(invalid))
                with self.assertRaises(ValueError):
                    report.summarize(path, groups)

    def test_saved_routes(self):
        results = json.loads((report.HERE / "results.json").read_text())
        self.assertEqual(results.keys(), report.TOPS.keys())
        for top, block in results.items():
            self.assertEqual(block["rtl_sha256"], report.digest(report.RTL))
            self.assertEqual(block["sha256"]["measure.tcl"], report.digest(report.HERE / "measure.tcl"))
            self.assertAlmostEqual(block["mapped_area_um2"], block["mapped_sequential_um2"]
                                   + block["mapped_combinational_um2"])
            self.assertGreater(block["area_um2"], block["mapped_area_um2"])
            expected = (22, 18) if top == "wave_clock" else (5, 4)
            self.assertEqual((block["clock_sinks"], block["endpoints"]), expected)
            self.assertEqual(block["uncertainty_ps"], report.UNCERTAINTY)
            self.assertEqual(set(block["corners"]), set(report.CORNERS))
            for corner, scenarios in block["corners"].items():
                self.assertEqual(set(scenarios), set(map(str, report.PERCENT)))
                for derate, row in scenarios.items():
                    with self.subTest(top=top, corner=corner, derate=derate):
                        self.assertEqual(row["pulse_checks"], 2 * block["clock_sinks"])
                        self.assertEqual(row["min_period_ps"], max(row["data_floor_ps"], row["pulse_floor_ps"]))
                        self.assertGreaterEqual(row["hold_slack_ps"], 0)
                        # Short periods and half-periods in ps from tile_joint2.
                        full, half = (9985, 4990) if top == "wave_clock" else {
                            "tt": (4790, 2392), "ff": (3091, 1543), "ss": (18176, 9085)
                        }[corner[:2]]
                        self.assertLessEqual(row["data_floor_ps"], full)
                        self.assertLessEqual(row["pulse_floor_ps"], 2 * half)
                        self.assertIn("rst", row["inputs"])
                        self.assertFalse(row["inputs"].keys() & report.ASYNC[top])
                        for output in row["outputs"].values():
                            self.assertLessEqual(0, output["early_ps"])
                            self.assertLessEqual(output["early_ps"], output["late_ps"])
                            if top == "wave_clock_bridge":
                                self.assertLess(output["late_ps"] + report.UNCERTAINTY, half)
