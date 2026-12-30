"""Exercise port packing and the single-driver graph contract."""

import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest

import networkx as nx

from surfing.single_rail import generic_frontend as frontend, map as mapper


class GraphTest(unittest.TestCase):
    def test_aliases_have_distinct_sinks(self):
        module = {
            "ports": {
                "x": dict(direction="input", bits=[2, 3, 4]),
                "y": dict(direction="output", bits=[2, 5, 5, 6]),
            },
            "cells": {
                "f": dict(type=mapper.PREFIX + "xor2_1", connections=dict(A=[2], B=[3], X=[5])),
                "g": dict(type=mapper.PREFIX + "inv_1", connections=dict(A=[5], Y=[6])),
            },
        }
        graph, gates, inputs, outputs = frontend.read_graph(module)
        self.assertEqual(inputs, [2, 3, 4])
        self.assertEqual(graph.degree(4), 0)
        self.assertEqual(len(set(outputs)), 4)
        self.assertTrue(all(not graph.out_degree(n) for n in outputs))
        self.assertEqual([gates[n] for n in outputs],
                         [(mapper.BUFFER, {"A": 2}), (mapper.BUFFER, {"A": 5}),
                          (mapper.BUFFER, {"A": 5}), ("inv_1", {"A": 5})])

    def test_rejects_invalid_drivers(self):
        module = {"ports": {"a": dict(direction="input", bits=[2]),
                            "b": dict(direction="output", bits=[3])}}
        for source, target, message in [(4, 3, "undriven"), (3, 3, "loop"), (3, 2, "drivers")]:
            with self.subTest(message=message):
                module["cells"] = {"f": dict(type=mapper.PREFIX + "inv_1",
                                             connections=dict(A=[source], Y=[target]))}
                with self.assertRaisesRegex(ValueError, message):
                    frontend.read_graph(module)

    def test_rejects_unsupported_top_names(self):
        with self.assertRaisesRegex(ValueError, "top module name"):
            frontend.read_rtl([], "foo; clean")


@unittest.skipUnless(shutil.which("yosys") and os.environ.get("SKY130HD"),
                     "requires Yosys and SKY130HD")
class RTLTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.liberty = Path(os.environ["SKY130HD"]) / mapper.TT

    def synthesize(self, source, *extra, lowering="abc"):
        rtl = self.root / "top file.sv"
        rtl.write_text(source)
        return frontend.synthesize(self.root / "build", [*extra, rtl], "kernel",
                                   self.liberty, lowering=lowering)

    def test_hierarchy_and_packed_order(self):
        child = self.root / "leaf.v"
        child.write_text("module leaf(input a, b, output y); assign y = a ^ b; endmodule\n")
        graph, gates, inputs, outputs, interface = self.synthesize("""
module kernel(input logic signed [2:4] x, output logic [6:5] echo,
              input logic enable, output logic hit, output logic [0:1] result);
  leaf u(x[3], enable, hit);
  assign echo = {x[4], x[4]};
  assign result = {~hit, hit};
endmodule
""", child)
        self.assertEqual(interface, json.loads((self.root / "build/interface.json").read_text()))
        self.assertEqual(interface["unused_inputs"], ["i2"])
        self.assertEqual([p["name"] for p in interface["ports"]], ["x", "echo", "enable", "hit", "result"])
        self.assertEqual(interface["ports"][0], dict(name="x", direction="input", width=3, offset=2,
                                                     signed=True, upto=True, bits=["i0", "i1", "i2"]))
        self.assertEqual(interface["inputs"], ["i0", "i1", "i2", "i3"])
        self.assertEqual(interface["outputs"], ["o0", "o1", "o2", "o3", "o4"])
        wires = dict(zip(inputs, interface["inputs"]))
        cells = []
        for net in nx.topological_sort(graph):
            if net not in gates:
                continue
            kind, sources = gates[net]
            wires[net] = f"n{net}"
            pins = {pin: wires[src] for pin, src in sources.items()}
            pins[mapper.output_pin(kind)] = wires[net]
            cells.append(dict(type=kind, pins=pins))
        design = dict(inputs=interface["inputs"], phases=[], cells=cells)
        for word in range(16):
            values = mapper.evaluate(design, word, nets=True)
            hit = ((word >> 1) ^ (word >> 3)) & 1
            expected = [word & 1, word & 1, hit, hit, 1 - hit]
            self.assertEqual([values[wires[n]] for n in outputs], expected)

    def test_complete_case_and_internal_constants(self):
        _, gates, _, outputs, _ = self.synthesize("""
module kernel(input logic [1:0] sel, input logic [3:0] d, output logic [2:0] y);
  logic bit_value;
  always_comb case (sel)
    0: bit_value = d[0];
    1: bit_value = d[1];
    2: bit_value = d[2];
    3: bit_value = d[3];
  endcase
  assign y = {1'b0, sel} + bit_value;
endmodule
""")
        self.assertEqual(len(outputs), 3)
        self.assertLessEqual({kind for kind, _ in gates.values()}, mapper.LOGIC)

    def test_rejects_unsupported_rtl(self):
        cases = [
            ("always_ff @(posedge a) y <= b;", "dff"),
            ("always_latch if (a) y <= b;", "latch"),
            ("assign y = a ? b : 1'bx;", "unknown"),
            ("assign y = a ? b : 1'bz;", "high-impedance"),
            ("assign y = a ^ a;", "constant output y"),
        ]
        for body, message in cases:
            with self.subTest(body=body), self.assertRaisesRegex(ValueError, message):
                self.synthesize(f"module kernel(input logic a, b, output logic y); {body} endmodule")

    def test_rejects_inout(self):
        with self.assertRaisesRegex(ValueError, "inout"):
            self.synthesize("module kernel(input a, inout b, output y); assign y = a & b; endmodule")

    def test_rejects_reachable_case_default(self):
        with self.assertRaisesRegex(ValueError, "outputs defined"):
            self.synthesize("""
module kernel(input logic [1:0] sel, input logic a, b, output logic y);
  always_comb case (sel)
    0: y = a;
    1: y = b;
    default: y = 1'bx;
  endcase
endmodule
""")

    def test_arithmetic_lowering_preserves_ports(self):
        source = "module kernel(input [3:0] a, b, output [4:0] s); assign s = a + b; endmodule"
        *_, reference = self.synthesize(source)
        for lowering in frontend.LOWERINGS[1:]:
            with self.subTest(lowering=lowering):
                _, gates, _, _, interface = self.synthesize(source, lowering=lowering)
                self.assertEqual(interface, reference)
                self.assertIn("maj3_1", {kind for kind, _ in gates.values()})
