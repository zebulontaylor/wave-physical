"""Check pulse boundaries and the equivalence of the actual emitted gates."""

from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest

import networkx as nx

from surfing.single_rail import generic_frontend, generic_proof as proof, map as mapper


def circuit():
    # Bank one forwards all three values. The outer banks include a
    # rewritten majority, a sized gate and two serial branch delays.
    graph = nx.DiGraph([(0, 3), (1, 3), (2, 3), (3, 4), (0, 4), (1, 5), (2, 5)])
    gates = {
        3: ("maj3_2", dict(A=0, B=1, C=2)),
        4: ("xor2_4", dict(A=3, B=0)),
        5: ("and2_1", dict(A=1, B=2)),
    }
    interface = dict(inputs=["i0", "i1", "i2"], outputs=["o0", "o1"])
    design = mapper.assemble(graph, gates, [0, 1, 2], [4, 5], 3, None, pulse=True,
                             assignment={0: 0, 1: 0, 2: 0, 3: 0, 4: 2, 5: 2}, interface=interface)
    cells = design["cells"]
    index = next(i for i, cell in enumerate(cells) if cell["name"] == "g4")
    pin = cells[index]["pins"]
    cells[index:index] = [
        dict(name="gpad1", stage=2, type="dlygate4sd3_1", pins=dict(A=pin["B"], X="delay1")),
        dict(name="gpad2", stage=2, type="clkdlybuf4s25_1", pins=dict(A="delay1", X="delay2")),
    ]
    pin["B"] = "delay2"
    return design


class BankTest(unittest.TestCase):
    def test_padded_data_and_bypass(self):
        design = circuit()
        self.assertEqual(proof.check(design), [4, 4, 2])
        netlists = dict(proof._netlists(design))
        self.assertIn("output n3;", netlists["stage0.v"])
        self.assertNotIn("output ", netlists["stage1.v"])
        self.assertIn("gpad1", netlists["stage2.v"])
        self.assertNotIn("pulse_relay", netlists["stage2.v"])

    def test_rejects_paths_skipping_a_relay(self):
        design = circuit()
        cells = {c["name"]: c for c in design["cells"]}
        cells["g4"]["pins"]["A"] = "n3"
        with self.assertRaisesRegex(ValueError, "mixed-stage data"):
            proof.check(design)

    def test_rejects_wrong_control_and_count(self):
        design = circuit()
        wrong = deepcopy(design)
        relay = next(c for c in wrong["cells"] if c["type"] == mapper.RELAY)
        relay["pins"]["E"] = relay["pins"]["FAST"]
        with self.assertRaisesRegex(ValueError, "pulse"):
            proof.check(wrong)
        design["banks"][0]["relays"] -= 1
        with self.assertRaisesRegex(ValueError, "relay counts"):
            proof.check(design)


@unittest.skipUnless(shutil.which("yosys") and shutil.which("yosys-abc")
                     and os.environ.get("SKY130HD"), "requires Yosys, ABC and SKY130HD")
class ProofTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.out = Path(work.name)
        self.rtl = self.out / "example.sv"
        self.liberty = Path(os.environ["SKY130HD"]) / mapper.TT

    def synthesize(self, text, lowering="abc"):
        self.rtl.write_text(text)
        graph, gates, inputs, outputs, self.interface = generic_frontend.synthesize(
            self.out, [self.rtl], "example", self.liberty, lowering=lowering)
        return mapper.assemble(graph, gates, inputs, outputs, 1, None, pulse=True,
                               interface=self.interface)

    def prove(self, design, lowering="abc"):
        proof.emit(self.out, design)
        return proof.prove(self.out, design, [self.rtl], self.interface, self.liberty,
                           lowering=lowering)

    def test_mixed_ports_and_rewritten_gates(self):
        self.synthesize("""
module example(input signed [2:4] x, output [7:6] y);
  assign y[6] = ((x[2] & x[3]) | (x[2] & x[4]) | (x[3] & x[4])) ^ x[4];
  assign y[7] = x[2] & x[3];
endmodule
""")
        design = circuit()
        result = self.prove(design)
        self.assertEqual(result["relays"], [4, 4, 2])
        self.assertEqual(result, json.loads((self.out / "proof.json").read_text()))
        self.assertIn(".i0(x[4])", (self.out / "collapsed.v").read_text())
        self.assertIn(".o1(y[7])", (self.out / "collapsed.v").read_text())
        self.assertIn("Networks are equivalent", (self.out / "cec.log").read_text())
        self.rtl.write_text(self.rtl.read_text().replace("x[2] & x[3];", "x[2] | x[3];"))
        with self.assertRaisesRegex(ValueError, "equivalence"):
            self.prove(design)
        self.assertFalse((self.out / "proof.json").exists())

    def test_tampered_gate_and_port_order(self):
        design = self.synthesize("""
module example(input a, b, output x, y);
  assign x = a ^ b;
  assign y = a;
endmodule
""")
        self.prove(design)
        (self.out / "mapped.v").write_text("module invalid; endmodule\n")
        with self.assertRaisesRegex(ValueError, "mapped.v differs"):
            proof.prove(self.out, design, [self.rtl], self.interface, self.liberty)
        design["outputs"] = design["outputs"][::-1]
        with self.assertRaisesRegex(ValueError, "mapped ports differ"):
            self.prove(design)

    def test_escaped_keywords(self):
        design = self.synthesize(r"""
module example(input [2:4] \input , input \case , output [7:5] \output , output \wire );
  assign \output = \input ^ {3{\case }};
  assign \wire = \input [3];
endmodule
""")
        self.prove(design)
        wrapper = (self.out / "collapsed.v").read_text()
        self.assertIn(r".i0(\input [4])", wrapper)
        self.assertIn(r".i3(\case )", wrapper)
        self.assertIn(r".o0(\output [5])", wrapper)
        self.assertIn(r".o3(\wire )", wrapper)

    def test_repeated_addends(self):
        design = self.synthesize("""
module example(input [7:0] x, output [8:0] z);
  assign z = x + x;
endmodule
""", lowering="csa")
        result = self.prove(design, lowering="csa")
        self.assertEqual(result["exhaustive"]["assignments"], 256)
        self.assertNotIn("non-driven nets", (self.out / "cec.log").read_text())

    def test_checked_arithmetic_certificate(self):
        design = self.synthesize("""
module example(input [10:0] x, y, output [11:0] z);
  assign z = x + y;
endmodule
""", lowering="majority")
        result = self.prove(design, lowering="majority")
        self.assertIn("weighted", result["arithmetic"]["method"])
        self.assertIn("Networks are equivalent", (self.out / "cec.log").read_text())
        (self.out / "arithmetic.json").write_text('{"z": {"leaves": [], "steps": []}}')
        with self.assertRaisesRegex(ValueError, "missing terms"):
            self.prove(design, lowering="majority")
