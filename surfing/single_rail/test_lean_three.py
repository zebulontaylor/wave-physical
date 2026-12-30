"""Check the factored carry and the three-bank compact mapping."""

from itertools import product
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import networkx as nx

from surfing.single_rail import lean_three, map as mapper


class LeanThreeTest(unittest.TestCase):
    def test_factored_carry(self):
        gates = {
            4: ("xnor2_1", dict(A=1, B=2)),
            5: ("o22ai_1", dict(A1=1, A2=2, B1=4, B2=3)),
        }
        graph = nx.DiGraph((source, net) for net, (_, pins) in gates.items()
                           for source in pins.values())
        lean_three.factor_carry(graph, gates, 5)
        pins = gates[5][1]
        term = pins["B1"]
        self.assertEqual(gates[term], ("and2_1", dict(A=1, B=2)))
        self.assertEqual(set(graph.predecessors(5)), set(pins.values()))
        self.assertEqual(set(graph.predecessors(term)), {1, 2})
        for a, b, c in product((0, 1), repeat=3):
            original = not ((a or b) and (a == b or c))
            factored = not ((a or b) and ((a and b) or c))
            self.assertEqual(original, factored)

    @unittest.skipUnless(os.environ.get("SKY130HD"), "set SKY130HD to the test library directory")
    def test_three_bank_proof(self):
        liberty = Path(os.environ["SKY130HD"]).resolve() / mapper.TT
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "mapped"
            result = lean_three.build(out, liberty)
            design = json.loads((out / "design.json").read_text())
            self.assertEqual([bank["relays"] for bank in design["banks"]], [20, 14, 10])
            self.assertEqual(result["delays"], 26)
            self.assertIn("Networks are equivalent", (out / "cec.log").read_text())
            self.assertIn("Networks are equivalent", (out / "products.log").read_text())
            cells = {cell["name"]: cell for cell in design["cells"]}
            self.assertEqual(cells["g239"]["stage"], 1)
            self.assertEqual(cells["g262"]["stage"], 2)
            self.assertIn("q1_239", cells["g262"]["pins"].values())


if __name__ == "__main__":
    unittest.main()
