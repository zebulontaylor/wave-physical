"""Check that majority carries preserve both outputs of each compressor."""

from copy import deepcopy
import json
import os
from pathlib import Path
import random
from tempfile import TemporaryDirectory
import unittest

import networkx as nx

from surfing.single_rail import balance, compact, lean_taper, map as mapper


class MajorityTest(unittest.TestCase):
    def setUp(self):
        self.inputs = range(6)
        self.gates = {
            6: ("and2_1", dict(A=0, B=1)),
            7: ("and2_1", dict(A=2, B=3)),
            8: ("and2_1", dict(A=4, B=5)),
            9: ("xor2_1", dict(A=6, B=7)),
            10: ("xor2_1", dict(A=9, B=8)),
            11: ("a22oi_1", dict(A1=6, A2=7, B1=9, B2=8)),
        }
        self.graph = nx.DiGraph((src, net) for net, (_, pins) in self.gates.items()
                                for src in pins.values())

    def test_all_products(self):
        before = mapper.assemble(self.graph, deepcopy(self.gates), self.inputs, [10, 11],
                                 1, 3, pulse=True)
        edits = lean_taper.replace_gates(self.graph, self.gates, self.inputs)
        self.assertEqual(edits, {"majority_carries": [11]})
        self.assertFalse(self.graph.has_edge(9, 11))
        after = mapper.assemble(self.graph, self.gates, self.inputs, [10, 11], 1, 3, pulse=True)
        for word in range(64):
            self.assertEqual(mapper.evaluate(before, word), mapper.evaluate(after, word))

    def test_reject_shared_product(self):
        self.graph.add_edge(6, 12)
        with self.assertRaisesRegex(ValueError, "product fanout"):
            lean_taper.replace_gates(self.graph, self.gates, self.inputs)

    @unittest.skipUnless(os.getenv("SKY130HD"), "set SKY130HD to the OpenROAD test library directory")
    def test_proved_dot(self):
        liberty = Path(os.environ["SKY130HD"]).resolve() / mapper.TT
        with TemporaryDirectory() as tmp:
            base, source, out = (Path(tmp) / name for name in ("base", "balanced", "majority"))
            compact.compile_dot(base, liberty, banks=2, depth=9)
            balance.balance(base, source, liberty, 1000, allowance=100, first_spread=1300)
            report = lean_taper.build(source, out, liberty)
            self.assertEqual(len(report["rewrite"]["majority_carries"]), 8)
            self.assertIn("Networks are equivalent", (out / "cec.log").read_text())
            self.assertEqual((source / "small.lib").read_bytes(), (out / "small.lib").read_bytes())
            before, after = (json.loads((folder / "design.json").read_text())
                             for folder in (source, out))
            self.assertEqual(before["banks"], after["banks"])
            rng = random.Random(15)
            for word in (0, 0xffffffff, *(rng.getrandbits(32) for _ in range(64))):
                self.assertEqual(mapper.evaluate(before, word), mapper.evaluate(after, word))


if __name__ == "__main__":
    unittest.main()
