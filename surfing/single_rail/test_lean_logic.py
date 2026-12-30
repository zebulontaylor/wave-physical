"""Check shared XOR and carry rewrites on the compact dot graph."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from surfing.single_rail import balance, compact, lean_logic, map as mapper


class LeanLogicTest(unittest.TestCase):
    def test_reject_lost_operand(self):
        gates = {
            10: ("xor2_1", dict(A=1, B=2)),
            11: ("xor2_1", dict(A=10, B=3)),
            12: ("a22oi_1", dict(A1=1, A2=2, B1=10, B2=3)),
        }
        with self.assertRaisesRegex(ValueError, "compressor inputs"):
            lean_logic.regroup(gates, [(11, 12, 2, 3, 3)])
        self.assertEqual(gates[10][1], dict(A=1, B=2))

    def test_carry_terms(self):
        design = dict(inputs=["q0_173", "q0_125", "q0_169", "q0_233", "q0_236"], phases=[],
                      cells=[
                          dict(name="g172", type="xnor2_1", pins=dict(A="q0_173", B="q0_125", Y="n172")),
                          dict(name="g174", type="o22ai_1",
                               pins=dict(A1="q0_173", A2="q0_125", B1="n172", B2="q0_169", Y="n174")),
                          dict(name="g238", type="xor2_1", pins=dict(A="q0_233", B="q0_236", X="n238")),
                          dict(name="g239", type="a22oi_1",
                               pins=dict(A1="q0_233", A2="q0_236", B1="n174", B2="n238", Y="n239")),
                          dict(name="carry4", type=mapper.RELAY, pins=dict(D="n174", X="out4")),
                          dict(name="carry5", type=mapper.RELAY, pins=dict(D="n239", X="out5")),
                      ])
        original = [mapper.evaluate(design, word) for word in range(32)]
        lean_logic.separate_terms(design)
        self.assertEqual([mapper.evaluate(design, word) for word in range(32)], original)

    @unittest.skipUnless(os.environ.get("SKY130HD"), "set SKY130HD to the test library directory")
    def test_reassociated_dot(self):
        liberty = Path(os.environ["SKY130HD"]) / mapper.TT
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            compact.compile_dot(root / "raw", liberty, banks=2, depth=9)
            base = root / "base"
            balance.balance(root / "raw", base, liberty, 1000, allowance=100, first_spread=1300)
            original = json.loads((base / "design.json").read_text())
            for profile in ("a", "b", "c"):
                with self.subTest(profile=profile):
                    out = root / profile
                    lean_logic.build(base, out, liberty, profile)
                    design = json.loads((out / "design.json").read_text())
                    self.assertEqual([b["relays"] for b in design["banks"]], [16, 10])
                    self.assertNotEqual(design["sha256"]["mapped.v"], original["sha256"]["mapped.v"])
                    self.assertIn("Networks are equivalent", (out / "cec.log").read_text())
                    for word in (0, 0xffffffff, 0x12345678, 0x1111ffff):
                        before = mapper.evaluate(original, word)
                        after = mapper.evaluate(design, word)
                        for cell in design["cells"]:
                            if cell["type"] == mapper.RELAY and cell["stage"] == 1:
                                self.assertEqual(after[cell["name"]], before[cell["name"]])
