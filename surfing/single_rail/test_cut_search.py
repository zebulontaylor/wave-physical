"""Check delay budgets and relay placement on small timing graphs."""

import os
from pathlib import Path
import tempfile
import unittest

import networkx as nx

from surfing.single_rail import cut_search, map as mapper


def chain(delays):
    graph = nx.path_graph(len(delays) + 1, create_using=nx.DiGraph)
    windows = {(a, b): (sum(delays[a:b]), sum(delays[a:b]))
               for a in graph for b in range(a, len(graph))}
    return graph, windows


class TimingCutTest(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("SKY130HD"), "set SKY130HD to the test library directory")
    def test_compact_timing_cut(self):
        liberty = Path(os.environ["SKY130HD"]) / mapper.TT
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "search"
            report = cut_search.search(root, liberty, [[1700, 1100]], [0], 450, 1250, 850, 150,
                                       compact=True)
            self.assertTrue(report["compact"])
            self.assertEqual(len(report["variants"]), 2)
            for row in report["variants"]:
                folder = root / row["variant"]
                self.assertIn("weighted product identity proved", (folder / "weights.log").read_text())
                for log in ("products.log", "cec.log"):
                    self.assertIn("Networks are equivalent", (folder / log).read_text())

    def test_asymmetric_budgets(self):
        graph, windows = chain([30, 70, 150, 40])
        assignment = cut_search.cut(graph, windows, [100, 150, 40])
        self.assertEqual(assignment, {0: 0, 1: 0, 2: 0, 3: 1, 4: 2})
        with self.assertRaisesRegex(ValueError, "no cut"):
            cut_search.cut(graph, windows, [100, 149, 40])

    def test_short_prefix_penalty(self):
        graph, windows = chain([10, 90, 150])
        assignment = cut_search.cut(graph, windows, [100, 250], early_ps=100, weight=1)
        self.assertEqual(assignment, {0: 0, 1: 0, 2: 0, 3: 1})

    def test_short_suffix_penalty(self):
        graph, windows = chain([150, 90, 10])
        assignment = cut_search.cut(graph, windows, [250, 100], early_ps=100, weight=1)
        self.assertEqual(assignment, {0: 0, 1: 0, 2: 1, 3: 1})

    def test_shared_net(self):
        graph = nx.DiGraph([(0, 1), (1, 2), (1, 3)])
        windows = {(a, b): (100 * (a != b), 100 * (a != b)) for a in graph
                   for b in nx.descendants(graph, a) | {a}}
        windows[0, 2] = windows[0, 3] = (200, 200)
        assignment = cut_search.cut(graph, windows, [100, 100])
        gates = {1: ("inv_1", {"A": 0}), 2: ("inv_1", {"A": 1}), 3: ("inv_1", {"A": 1})}
        design = mapper.assemble(graph, gates, [0], [2, 3], 2, 1, pulse=True, assignment=assignment)
        self.assertEqual([bank["relays"] for bank in design["banks"]], [1, 2])

    def test_invalid_assignment(self):
        graph, _ = chain([10, 90])
        gates = {1: ("inv_1", {"A": 0}), 2: ("inv_1", {"A": 1})}
        for assignment in ({0: 0, 1: 1, 2: 0}, {0: 1, 1: 1, 2: 1}, {0: 0, 1: 1}):
            with self.assertRaisesRegex(ValueError, "invalid bank assignment"):
                mapper.assemble(graph, gates, [0], [2], 2, 2, assignment=assignment)
