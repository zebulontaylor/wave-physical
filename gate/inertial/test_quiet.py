from pathlib import Path
import unittest
from unittest.mock import Mock

from .quiet import arrivals, inspect, routed


def wire(source, sink, rise=0, fall=0):
    return routed.Gate(sink, (source,), 2, ((rise, fall),) * 2)


class QuietTest(unittest.TestCase):
    def setUp(self):
        # A split net drives a buffer and the second input of a conditional gate.
        self.nodes = [
            wire("launch/Q", "src/A"),
            routed.Gate("src/X", ("src/A",), 2, ((1000, 2000),) * 2),
            wire("src/X", "buf/A", 100, 200),
            routed.Gate("buf/X", ("buf/A",), 2, ((5000, 9000),) * 2),
            wire("launch/Q", "xor/A"),
            wire("src/X", "xor/B"),
            routed.Gate("xor/X", ("xor/A", "xor/B"), 6,
                        ((50000, 60000),) * 4 + ((9000, 10000), (6000, 8000)) * 2),
            wire("buf/X", "q0/D"),
            wire("xor/X", "q1/D"),
        ]
        self.circuit = routed.Circuit({"launch/Q": None}, self.nodes, {"q0/D": 0, "q1/D": 0})
        self.rows = [dict(name=n + "/X", early_ps=10, late_ps=80, guard_ps=20)
                     for n in ("src", "buf", "xor")]

    def test_conditional_fanout_and_capture_wires(self):
        branches = inspect(self.circuit, self.rows, 100, 20)
        self.assertEqual(len(branches), 4)
        xor, buf, q0, q1 = branches
        self.assertEqual(buf["sink"], "buf/A")
        self.assertEqual(buf["available_rise_fs"], 9900)
        self.assertEqual(buf["margin_fs"], 900)
        self.assertEqual(buf["guard_slack_fs"], -10000)
        self.assertEqual(xor["fall_fs"], 10000)
        self.assertEqual(xor["margin_fs"], 0)
        self.assertNotIn("margin_fs", q0)
        self.assertNotIn("margin_fs", q1)

    def test_directional_wire_and_inversion(self):
        edges = {"src/X": (10000, 20000, 70000, 80000)}
        for lut, high, low in ((2, 30100, 9900), (1, 9900, 30100)):
            with self.subTest(lut=lut):
                self.nodes[3] = routed.Gate("buf/X", ("buf/A",), lut, ((5000, 9000),) * 2)
                b, = [b for b in inspect(self.circuit, self.rows, 100, 20, edges)
                      if b["sink"] == "buf/A"]
                self.assertEqual((b["available_rise_fs"], b["available_fall_fs"]), (high, low))
                self.assertEqual(b["nominal_threshold_fs"], max(85000 - high, 89000 - low))

    def test_source_coverage_and_period(self):
        with self.assertRaisesRegex(ValueError, "outputs differ"):
            inspect(self.circuit, self.rows[:-1], 100, 20)
        with self.assertRaisesRegex(ValueError, "positive"):
            inspect(self.circuit, self.rows, 0, 20)
        self.nodes.pop()
        with self.assertRaisesRegex(ValueError, "without a consumer"):
            inspect(self.circuit, self.rows, 100, 20)

    def test_directional_arrivals_match_rounded_timing(self):
        path = Mock(spec=Path)
        path.read_text.return_value = "src/X 0.010001 0.02 0.07 0.079999"
        self.assertEqual(arrivals(path, self.rows[:1])["src/X"], (10001, 20000, 70000, 79999))
        path.read_text.return_value = "src/X 0.010001 0.02 0.07 0.080001"
        with self.assertRaisesRegex(ValueError, "disagrees"):
            arrivals(path, self.rows[:1])
