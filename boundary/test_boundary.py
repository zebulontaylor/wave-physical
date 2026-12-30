"""Offline checks for the five-word boundary and loaded return timing."""

import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from boundary.interface import TILES, arrivals, capacitance
from boundary.run import RTL
from screen import CORNERS, digest


def read(name):
    return json.loads((HERE / name).read_bytes())


class BoundaryTests(unittest.TestCase):
    def test_standalone(self):
        result = read("results.json")
        self.assertEqual(digest(RTL), result["sha256"][RTL.name])
        self.assertEqual(digest(HERE / "measure.tcl"), result["sha256"]["measure.tcl"])
        self.assertEqual(result["clock_sinks"], 218)
        self.assertEqual(set(result["corners"]), set(CORNERS))
        for corner in result["corners"].values():
            self.assertEqual(set(corner), {"0", "5"})
            for stats in corner.values():
                self.assertEqual(stats["pulse_checks"], 436)
                self.assertGreater(stats["hold_slack_ps"], 0)
                self.assertEqual(stats["min_period_ps"],
                                 max(stats["data_floor_ps"], stats["pulse_floor_ps"]))
                self.assertEqual(len(stats["inputs"]), 43)
                self.assertEqual(len(stats["outputs"]), 43)

    def test_return_budget(self):
        sources = read("interface_sources.json")
        for name, expected in sources["boundary"].items():
            self.assertEqual(digest(HERE / name), expected)
        links = read("interface.json")
        self.assertEqual(set(links), set(TILES))
        for trial, table in links.items():
            self.assertEqual(set(table), {"tt", "ff", "ss"})
            self.assertEqual(set(sources[trial]), {"routed.v", "routed.spef"})
            for corners in table.values():
                self.assertEqual(set(corners), {"0", "5"})
                for pins in corners.values():
                    self.assertEqual(set(pins), {f"result[{i}]" for i in range(40)})
                    for row in pins.values():
                        for name in ("load_ff", "slew_ps"):
                            self.assertGreater(row["min_" + name], 0)
                            self.assertLessEqual(row["min_" + name], row["max_" + name])
                        self.assertLessEqual(row["early_ps"], row["late_ps"])
                        self.assertGreater(row["early_ps"] - row["hold_ps"], 20)

    def test_transition_inventory(self):
        text = "".join(f" 0.21 0.001 1.22 v sums[{i}] (out)\n" for i in range(40))
        self.assertEqual(len(arrivals(text, "fall")), 40)
        for bad in (text + text, text.replace("v", "^"), text.split("\n", 1)[1]):
            with self.assertRaises(ValueError):
                arrivals(bad, "fall")

    def test_load_polarity(self):
        template = """Net result[{i}]
 Pin capacitance: 0.005-0.010
 Wire capacitance: 0.007
 Total capacitance: 0.012-0.017
 Number of drivers: 1
 Number of loads: 5
 Number of pins: 6

"""
        text = "".join(template.format(i=i) for i in range(40))
        lib = ('cell ("sky130_fd_sc_hd__edfxtp_1") pin ("D") '
               'fall_capacitance : 0.002 rise_capacitance : 0.001 timing (')
        loads = capacitance(text, lib)
        self.assertGreater(loads["result[0]"]["fall"], loads["result[0]"]["rise"])
        with self.assertRaises(ValueError):
            capacitance(text.replace("loads: 5", "loads: 4"), lib)


if __name__ == "__main__":
    unittest.main()
