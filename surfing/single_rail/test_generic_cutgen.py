"""Check generic cut timing and relay sharing on small combinational graphs."""

import os
from pathlib import Path
import unittest
from unittest.mock import patch

import networkx as nx

from surfing.single_rail import cut_search, generic_cutgen, map as mapper


def chain(delays):
    graph = nx.path_graph(len(delays) + 1, create_using=nx.DiGraph)
    gates = {i: ("inv_1", {"A": i - 1}) for i in range(1, len(graph))}
    windows = {(i, j): (sum(delays[i:j]),) * 2 for i in graph for j in range(i, len(graph))}
    gate_paths = {(i, j): sum(delays[i - 1:j]) for i in gates for j in range(i, len(graph))}
    return (graph, gates, [0], [len(delays)]), (windows, gate_paths)


class CutTest(unittest.TestCase):
    def test_single_bank_and_too_many_banks(self):
        netlist, _ = chain([42])
        self.assertEqual([a for _, a in generic_cutgen.cuts(*netlist, 1, liberty=None)],
                         [{0: 0, 1: 0}])
        self.assertEqual(list(generic_cutgen.cuts(*netlist, 2, liberty=None)), [])

    def test_timing_over_depth(self):
        netlist, timing = chain([20, 20, 20, 20, 80])
        with patch.object(generic_cutgen, "path_windows", return_value=timing):
            _, assignment = next(generic_cutgen.cuts(*netlist, 2, liberty=None))
        self.assertEqual(assignment, {0: 0, 1: 0, 2: 0, 3: 0, 4: 0, 5: 1})

    def test_allowance_for_relay_response(self):
        netlist, timing = chain([100] * 8)
        with patch.object(generic_cutgen, "path_windows", return_value=timing):
            cuts = list(generic_cutgen.cuts(*netlist, 2, liberty=None, limit=2))
        self.assertEqual([sum(a[n] == 0 for n in netlist[1]) for _, a in cuts], [4, 5])

    def test_four_banks_and_bypass(self):
        (graph, gates, inputs, outputs), timing = chain([10, 10, 10, 10])
        graph.add_edge(0, 4)
        gates[4] = ("xor2_1", {"A": 3, "B": 0})
        timing[0][0, 4] = (10, 40)
        with patch.object(generic_cutgen, "path_windows", return_value=timing):
            _, assignment = next(generic_cutgen.cuts(graph, gates, inputs, outputs, 4, liberty=None))
        self.assertEqual(assignment, {0: 0, 1: 0, 2: 1, 3: 2, 4: 3})
        banks = cut_search.bank_windows(graph, timing[0], assignment, 4)
        self.assertEqual([set(bank) for bank in banks], [{0, 1}, {0, 2}, {0, 3}, {4}])

    def test_shared_wire_and_unused_input(self):
        graph = nx.DiGraph([(1, 4), (4, 5), (4, 6)])
        graph.add_node(3)
        gates = {i: ("inv_1", {"A": src}) for src, i in graph.edges}
        windows = {(i, i): (0, 0) for i in graph}
        windows.update({(1, 4): (10, 10), (4, 5): (10, 10), (4, 6): (10, 10),
                        (1, 5): (20, 20), (1, 6): (20, 20)})
        gate_paths = {(4, 4): 10, (4, 5): 20, (4, 6): 20, (5, 5): 10, (6, 6): 10}
        with patch.object(generic_cutgen, "path_windows", return_value=(windows, gate_paths)):
            _, assignment = next(generic_cutgen.cuts(graph, gates, [1, 3], [5, 6], 2, liberty=None))
        self.assertEqual(assignment, {1: 0, 3: 0, 4: 0, 5: 1, 6: 1})

    def test_deterministic_distinct_cuts(self):
        netlist, timing = chain([20] * 9)
        with patch.object(generic_cutgen, "path_windows", return_value=timing):
            first = list(generic_cutgen.cuts(*netlist, 3, liberty=None, limit=3))
            second = list(generic_cutgen.cuts(*netlist, 3, liberty=None, limit=3))
        self.assertEqual(first, second)
        self.assertEqual(len(first), 3)
        self.assertEqual(len({tuple(a.items()) for _, a in first}), 3)
        for _, assignment in first:
            self.assertEqual({assignment[g] for g in netlist[1]}, {0, 1, 2})

    @unittest.skipUnless(os.environ.get("SKY130HD"), "set SKY130HD to the OpenROAD test library directory")
    def test_opensta(self):
        liberty = Path(os.environ["SKY130HD"]) / mapper.TT
        netlist, _ = chain([1, 1, 1])
        graph, gates, inputs, outputs = netlist
        graph.add_node(7)
        inputs.append(7)
        _, assignment = next(generic_cutgen.cuts(graph, gates, inputs, outputs, 3, liberty=liberty))
        self.assertEqual(assignment, {0: 0, 1: 0, 2: 1, 3: 2, 7: 0})
