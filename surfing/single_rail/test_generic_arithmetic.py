"""Check lowered RTL and inject arithmetic and wiring faults into the proof inputs."""

import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

from surfing.single_rail import generic_arithmetic as arithmetic, generic_frontend, map as mapper


@unittest.skipUnless(shutil.which("yosys"), "requires Yosys")
class ArithmeticTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)

    def elaborate(self, source):
        path = self.out / "source.sv"
        path.write_text(source)
        mapper.yosys(self.out, "rtl", generic_frontend.read_rtl([path], "kernel")
                     + "write_json rtl.json\n")

    def read(self, name):
        return json.loads((self.out / name).read_text())

    def lower(self, variant="csa"):
        arithmetic.lower(self.out, "kernel", variant=variant)
        return arithmetic.prove(self.out, "kernel")

    def check_words(self, expected):
        module = self.read("logic.json")["modules"]["kernel"]
        inputs, outputs = generic_frontend.port_nets(module)
        cells = [dict(type=c["type"].removeprefix(mapper.PREFIX),
                      pins={p: n for p, (n,) in c["connections"].items()})
                 for c in module["cells"].values()]
        logic = dict(inputs=inputs, cells=cells, phases=[])
        for word in range(1 << len(inputs)):
            values = mapper.evaluate(logic, word, nets=True)
            result = sum(values[n] << i for i, n in enumerate(outputs))
            self.assertEqual(result, expected(word), f"input {word}")

    def test_asymmetric_products_and_addition(self):
        self.elaborate("""
module kernel(input [2:0] x, input [0:1] y, input [3:0] z,
              output [4:0] products, output [2:0] low);
    wire [4:0] xy = x * y;
    assign products = xy + z[1:0] * z[3:2];
    assign low = x + y + z;
endmodule
""")

        def expected(word):
            x, y, z = word & 7, (word >> 3) & 3, word >> 5
            return x * y + (z & 3) * (z >> 2) + (((x + y + z) & 7) << 5)

        for variant in ("csa", "majority"):
            with self.subTest(variant=variant):
                proof = self.lower(variant)
                self.assertEqual(proof["outputs"]["products"]["terms"], 10)
                self.check_words(expected)

    def test_accumulate_and_truncate(self):
        self.elaborate("""
module kernel(input [2:0] factor, input [4:0] bias, output [3:0] value);
    assign value = factor * factor + bias + factor;
endmodule
""")
        self.lower()
        self.check_words(lambda w: ((w & 7) ** 2 + (w >> 3) + (w & 7)) & 15)

    def test_dense_column_and_duplicate_inputs(self):
        self.elaborate("""
module kernel(input [6:0] sample, output reg [3:0] count);
    always_comb begin
        count = sample[0];
        for (int i = 0; i < 7; i++) count = count + sample[i];
    end
endmodule
""")
        self.lower()
        self.check_words(lambda w: w.bit_count() + (w & 1))

    def test_reject_visible_truncation_and_signed_operands(self):
        self.elaborate("""
module kernel(input [2:0] x, y, output [5:0] result);
    wire [3:0] low = x * y;
    assign result = low + x;
endmodule
""")
        with self.assertRaisesRegex(ValueError, "truncated intermediate"):
            self.lower()
        self.elaborate("""
module kernel(input signed [2:0] x, y, output signed [5:0] result);
    assign result = x * y;
endmodule
""")
        with self.assertRaisesRegex(ValueError, "unsigned"):
            self.lower()

    def test_proof_rejects_bad_wiring(self):
        self.elaborate("""
module kernel(input [3:0] x, y, output [7:0] product);
    assign product = x * y;
endmodule
""")
        self.lower()
        logic = self.read("logic.json")
        module = logic["modules"]["kernel"]
        pins = next(c["connections"] for c in module["cells"].values()
                    if c["type"].endswith("o22ai_1"))
        pins["B1"] = pins["A1"]
        (self.out / "logic.json").write_text(json.dumps(logic))
        with self.assertRaisesRegex(ValueError, "identity failed"):
            arithmetic.prove(self.out, "kernel")
        self.lower()
        logic = self.read("logic.json")
        for table in ("ports", "netnames"):
            logic["modules"]["kernel"][table]["product"]["bits"].reverse()
        (self.out / "logic.json").write_text(json.dumps(logic))
        with self.assertRaisesRegex(ValueError, "output bits differ"):
            arithmetic.prove(self.out, "kernel")

    def test_proof_rejects_wrong_weights_and_dropped_carry(self):
        self.elaborate("""
module kernel(input [3:0] x, y, output [4:0] sum);
    assign sum = x + y;
endmodule
""")
        self.lower()
        records = self.read("arithmetic.json")
        records["sum"]["leaves"][0][0] += 1
        (self.out / "arithmetic.json").write_text(json.dumps(records))
        with self.assertRaisesRegex(ValueError, "unexpected term"):
            arithmetic.prove(self.out, "kernel")
        self.lower()
        records = self.read("arithmetic.json")
        records["sum"]["steps"][0][2] = None
        (self.out / "arithmetic.json").write_text(json.dumps(records))
        with self.assertRaisesRegex(ValueError, "invalid compressor"):
            arithmetic.prove(self.out, "kernel")

    def test_proof_rejects_bad_gate_pins(self):
        self.elaborate("""
module kernel(input [2:0] x, y, output [3:0] result);
    assign result = x + y;
endmodule
""")
        self.lower()
        logic = self.read("logic.json")
        gate = next(iter(logic["modules"]["kernel"]["cells"].values()))
        del gate["connections"]["A"]
        (self.out / "logic.json").write_text(json.dumps(logic))
        with self.assertRaisesRegex(ValueError, "invalid arithmetic pins"):
            arithmetic.prove(self.out, "kernel")


if __name__ == "__main__":
    unittest.main()
