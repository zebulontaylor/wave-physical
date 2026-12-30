"""Check the recoded sum and carry at a compact dot boundary."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import networkx as nx

from surfing.single_rail import balance, compact, lean_carry, lean_cut, map as mapper


class LeanCarryTest(unittest.TestCase):
    def test_compressor(self):
        gates = {
            172: ("xnor2_1", dict(A=173, B=125)),
            174: ("o22ai_1", dict(A1=173, A2=125, B1=172, B2=169)),
            38: ("xor2_1", dict(A=172, B=169)),
        }
        graph = nx.DiGraph((src, net) for net, (_, pins) in gates.items() for src in pins.values())
        assignment = {173: 0, 125: 0, 169: 0, 172: 1, 174: 1, 38: 1}
        original = mapper.assemble(graph, gates, [173, 125, 169], [38, 174],
                                   2, None, pulse=True, assignment=assignment)
        lean_carry.split_carry(graph, gates, assignment)
        self.assertEqual(set(graph.edges), {(src, net) for net, (_, pins) in gates.items()
                                            for src in pins.values()})
        self.assertEqual({n for n in gates if assignment[n] == 0}, {172, 272})
        edited = mapper.assemble(graph, gates, [173, 125, 169], [38, 174],
                                 2, None, pulse=True, assignment=assignment)
        for word in range(8):
            before = mapper.evaluate(original, word)
            after = mapper.evaluate(edited, word)
            for relay in ("l1_38", "l1_174"):
                self.assertEqual(after[relay], before[relay])

    @unittest.skipUnless(os.getenv("SKY130HD"), "set SKY130HD to the test library directory")
    def test_proved_cut(self):
        liberty = Path(os.environ["SKY130HD"]).resolve() / mapper.TT
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            compact.compile_dot(root / "raw", liberty, banks=2, depth=9)
            plan = balance.balance(root / "raw", root / "base", liberty, 1000,
                                   allowance=100, first_spread=1300)
            remove = [e["sink"] for e in plan["edits"] for _ in range(e["count"])
                      if e["sink"] in ("l0_231/D", "l0_234/D", "l0_256/D")]
            lean_cut.build(root / "base", root / "cut", liberty, advance=[258, 259, 260],
                           swap=["g236/A/B", "g239/B1/B2"], remove=remove, add=["l0_173/D"])
            report = lean_carry.build(root / "cut", root / "edited", liberty,
                                      generate=True, carry_or=True)
            design = json.loads((root / "edited/design.json").read_text())
            cells = {cell["name"]: cell for cell in design["cells"]}
            self.assertEqual([bank["relays"] for bank in design["banks"]], [15, 10])
            self.assertEqual(cells["g174"]["pins"], dict(A1="q0_272", A2="q0_272",
                                                        B1="q0_172", B2="q0_169", Y="n174"))
            self.assertEqual(cells["g237"]["pins"]["A1"], "n275")
            self.assertEqual(cells["g237"]["pins"]["A2"], "n275")
            self.assertEqual(cells["g239"]["pins"]["B2"], "n274")
            self.assertEqual(cells["g274"]["pins"]["A"], "n273")
            self.assertNotIn("l0_173", cells)
            self.assertNotIn("l0_125", cells)
            self.assertNotIn("l0_173/D", {e["sink"] for e in report["edits"]})
            self.assertIn("Networks are equivalent", (root / "edited/cec.log").read_text())
            for word in (0, 0xffffffff, 0x12345678, 0x1111ffff):
                values = mapper.evaluate(design, word)
                expected = sum(((word >> i) & 15) * ((word >> (i + 16)) & 15)
                               for i in range(0, 16, 4))
                self.assertEqual(sum(values[f"l1_{34+i}"] << i for i in range(10)), expected)


if __name__ == "__main__":
    unittest.main()
