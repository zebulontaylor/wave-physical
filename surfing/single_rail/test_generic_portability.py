"""Check that RTL identifiers do not select a circuit or change the bit packing."""

import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

from surfing.single_rail import generic, generic_vectors


RTL = """module {top}(input [5:3] {a}, input [1:2] {b},
                     output [8:4] {product}, output [0:1] {flags});
  assign {product} = {a} * {b};
  assign {flags}[0] = {a}[4] ^ {b}[1];
  assign {flags}[1] = {a}[5] | {b}[2];
endmodule
"""


def expected(a, b):
    # The right end of each packed range holds its least significant bit.
    high = ((a >> 1) ^ (b >> 1)) & 1
    low = (a >> 2) | (b & 1)
    return (high << 6) | (low << 5) | (a * b)


@unittest.skipUnless(os.environ.get("SKY130HD") and all(
    shutil.which(tool) for tool in ("yosys", "yosys-abc", "sta")),
    "requires SKY130HD, Yosys, ABC and OpenSTA")
class PortabilityTest(unittest.TestCase):
    def compile(self, root, top, a, b, product, flags):
        source = root / f"{top}.sv"
        source.write_text(RTL.format(top=top, a=a, b=b, product=product, flags=flags))
        out = root / top
        report = generic.compile_rtl(out, [source], top, banks=(2,), variants=3,
                                     beam=2, shortlist=1)
        winner, = report["shortlist"]
        folder = out / winner["path"]
        proof = json.loads((folder / "proof.json").read_text())
        self.assertEqual((proof["top"], proof["output_bits"]), (top, 7))
        design = json.loads((folder / "design.json").read_text())
        self.assertEqual(generic_vectors.results(design, range(32)),
                         [expected(a, b) for b in range(4) for a in range(8)])
        return winner["steps"], winner["estimate"], (folder / "mapped.v").read_bytes()

    def test_renaming_top_and_ports_preserves_selection(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            original = self.compile(root, "dot4", "a", "b", "sum", "flags")
            # Use names that also appear inside the physical and proof wrappers.
            renamed = self.compile(root, "pulse_relay", "phase0", "eval0", "dut", "X")
            self.assertEqual(original, renamed)
