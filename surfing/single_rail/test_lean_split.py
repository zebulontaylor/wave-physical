"""Check the split carry's clock paths and preservation of relay data pins."""

from collections import Counter
import unittest

from surfing.single_rail import map as mapper
from surfing.single_rail import lean_split


class SplitTest(unittest.TestCase):
    def setUp(self):
        cells = []
        phases = ["phase0", "phase1"]
        evaluates = ["eval0", "eval1"]
        for stage, numbers in enumerate((
                [34, 35, 36, 37, 169, 171, 172, 236, 237, 259, 260, 265, 267, 268, 272],
                range(34, 44))):
            fast = mapper.buffer_tree(cells, stage, phases[stage], 1)[0]
            enable = mapper.buffer_tree(cells, stage, evaluates[stage], 1, "e")[0]
            for n in numbers:
                cells.append(dict(name=f"l{stage}_{n}", stage=stage, type=mapper.RELAY,
                                  pins=dict(D=f"d{stage}_{n}", E=enable, FAST=fast, X=f"q{stage}_{n}")))
        self.design = dict(cells=cells, phases=phases, evaluates=evaluates, banks=[{}, {}])

    def test_stagger(self):
        old = {c["name"]: c["pins"].copy() for c in self.design["cells"] if c["type"] == mapper.RELAY}
        lean_split.stagger(self.design)
        pins = {c["name"]: c["pins"] for c in self.design["cells"]}
        self.assertEqual(pins["eclk0"]["A"], "eval0")
        self.assertEqual(pins["ebuf0_0"]["A"], "eval0")
        self.assertEqual(pins["ebuf0_1"]["A"], pins["eclk0"]["X"])
        self.assertEqual(pins["clk0"]["A"], "phase0")
        self.assertEqual(pins["buf0_1"]["A"], "phase0")
        self.assertEqual(pins["eclk1"]["A"], "eval1")
        self.assertEqual(pins["ebuf1_1"]["A"], pins["eclk1"]["X"])
        self.assertEqual(pins["clk1"]["A"], "phase1")
        self.assertEqual(pins["l0_236"]["E"], pins["ebuf0_1"]["X"])
        self.assertEqual(pins["l0_171"]["E"], pins["eclk0"]["X"])
        self.assertEqual(pins["l0_237"]["E"], pins["ebuf0_0"]["X"])
        self.assertEqual(Counter(pins[n]["E"] for n in old if n.startswith("l0_")),
                         {"eroot0": 7, "eleaf0_0": 7, "eleaf0_1": 1})
        self.assertEqual(Counter(pins[n]["FAST"] for n in old if n.startswith("l0_")),
                         {"root0": 8, "leaf0_1": 7})
        for n in range(34, 44):
            self.assertEqual(pins[f"l1_{n}"]["E"], "eroot1" if n < 42 else "eleaf1_1")
            self.assertEqual(pins[f"l1_{n}"]["FAST"], "root1")
        for name, before in old.items():
            for pin in ("D", "X"):
                self.assertEqual(pins[name][pin], before[pin])

    def test_reject_different_cut(self):
        self.design["cells"].pop()
        with self.assertRaisesRegex(ValueError, "expected the 15 internal"):
            lean_split.stagger(self.design)


if __name__ == "__main__":
    unittest.main()
