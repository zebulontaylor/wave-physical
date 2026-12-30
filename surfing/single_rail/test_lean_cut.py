"""Check bank moves and pin swaps on the compact two-bank dot."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import networkx as nx

from surfing.single_rail import balance, compact, lean_cut, map as mapper


class LeanCutTest(unittest.TestCase):
    def test_exchange_updates_graph_and_all_fanout(self):
        graph = nx.DiGraph([(1, 3), (1, 4), (2, 5)])
        gates = {n: ("xor2_1", {"A": 0, "B": 1 if n < 5 else 2}) for n in (3, 4, 5)}
        gates.update({1: ("and2_1", {}), 2: ("and2_1", {})})
        lean_cut.exchange_terms(graph, gates, 1, 2)
        self.assertEqual(set(graph.edges), {(2, 3), (2, 4), (1, 5)})
        self.assertEqual([gates[n][1]["B"] for n in (3, 4, 5)], [2, 2, 1])

    def test_swap_only_symmetric_inputs(self):
        gates = {1: ("a22oi_1", dict(A1=2, A2=3, B1=4, B2=5))}
        lean_cut.swap_inputs(gates, ["g1/B1/B2"])
        self.assertEqual(gates[1][1], dict(A1=2, A2=3, B1=5, B2=4))
        with self.assertRaisesRegex(ValueError, "asymmetric"):
            lean_cut.swap_inputs(gates, ["g1/A1/B1"])

    @unittest.skipUnless(os.getenv("SKY130HD"), "set SKY130HD to the test library directory")
    def test_move_both_ways(self):
        liberty = Path(os.environ["SKY130HD"]).resolve() / mapper.TT
        with TemporaryDirectory() as tmp:
            base, source, out = (Path(tmp) / name for name in ("base", "source", "edited"))
            compact.compile_dot(base, liberty, banks=2, depth=9)
            plan = balance.balance(base, source, liberty, 1000, allowance=100, first_spread=1300)
            removed = [e["sink"] for e in plan["edits"] if e["sink"] == "l0_231/D"]
            revised = lean_cut.build(source, out, liberty, advance=[258, 259, 260],
                                     retreat=[236], swap=["g239/B1/B2"], exchange=[171, 233],
                                     add=["l0_173/D", "l0_173/D"], remove=removed)
            cells = {c["name"]: c for c in json.loads((out / "design.json").read_text())["cells"]}
            self.assertEqual(cells["g236"]["stage"], 1)
            self.assertEqual(cells["g260"]["stage"], 0)
            self.assertEqual(cells["g239"]["pins"]["B1"], "n174")
            self.assertEqual(cells["g239"]["pins"]["A1"], "q0_233")
            self.assertEqual(cells["g237"]["pins"]["B2"], "n171")
            self.assertNotIn("l0_236", cells)
            self.assertIn("l0_259", cells)
            self.assertEqual(next(e["count"] for e in revised["edits"] if e["sink"] == "l0_173/D"), 2)
            self.assertIn("Networks are equivalent", (out / "cec.log").read_text())
            with self.assertRaisesRegex(ValueError, "invalid bank assignment"):
                lean_cut.build(source, Path(tmp) / "bad", liberty, advance=[259])


if __name__ == "__main__":
    unittest.main()
