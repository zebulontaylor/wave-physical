"""Exercise compressor and pin choices on small, exhaustively checked graphs."""

from copy import deepcopy
import os
from pathlib import Path
import unittest

import networkx as nx

from surfing.single_rail import generic_proof, generic_rewrite, generic_structural, map as mapper


def network(kind, *, tap=False):
    inputs = [8, 14, 23, 40, 57, 61, 67]
    gates = {
        15: ("and2_1", dict(A=14, B=8)),
        30: ("and2_1", dict(A=23, B=40)),
        83: ("and2_1", dict(A=57, B=61)),
        112: (generic_rewrite.SHARED[kind], dict(B=15, A=30)),
        116: ("xnor2_1", dict(A=83, B=112)),
        174: (kind, dict(A1=83, A2=112, B1=15, B2=30)),
    }
    outputs = [116, 174]
    if tap:
        gates[200] = "inv_1", dict(A=15)
        outputs.append(200)
    return generic_rewrite._graph(gates, inputs), gates, inputs, outputs


def assemble(netlist, banks=1, *, late=()):
    graph, gates, inputs, outputs = netlist
    interface = dict(inputs=[f"source{i}" for i in inputs], outputs=[f"result{i}" for i in outputs])
    assignment = {net: int(net in late) for net in graph}
    return mapper.assemble(graph, gates, inputs, outputs, banks, None, pulse=True,
                           assignment=assignment, interface=interface)


class RewriteTest(unittest.TestCase):
    def equivalent(self, base, candidate):
        self.assertEqual(generic_proof.check(base), generic_proof.check(candidate))
        for word in range(1 << len(base["inputs"])):
            original = mapper.evaluate(base, word, nets=True)
            modified = mapper.evaluate(candidate, word, nets=True)
            self.assertEqual([original[n] for n in base["outputs"]],
                             [modified[n] for n in candidate["outputs"]])

    def test_product_and_split(self):
        for kind in generic_rewrite.SHARED:
            with self.subTest(kind=kind):
                netlist = network(kind)
                original = deepcopy(netlist[1])
                base = assemble(netlist)
                choices = {}
                for label, graph, gates in generic_rewrite.variants(*netlist):
                    self.assertTrue(nx.is_directed_acyclic_graph(graph))
                    self.assertIn(67, graph)
                    self.equivalent(base, assemble((graph, gates, *netlist[2:])))
                    choices[label] = gates
                self.assertEqual(netlist[1], original)
                self.assertEqual(choices["majority"][174][0], "maj3_1")
                self.assertEqual(choices["majority"][15][0], "nand2_1")
                self.assertNotIn(112, choices["split"][174][1].values())
                self.assertEqual(len(list(generic_rewrite.variants(*netlist, limit=1))), 1)

    def test_shared_product_and_bad_stack(self):
        netlist = network("a22oi_1", tap=True)
        self.assertNotIn("majority", [label for label, *_ in generic_rewrite.variants(*netlist)])
        netlist[1][112] = "xnor2_1", netlist[1][112][1]
        self.assertFalse(list(generic_rewrite.variants(*netlist)))

    def test_absorb_carry_inversion(self):
        _, gates, inputs, _ = network("a22oi_1")
        gates[174] = "maj3_1", dict(A=83, B=30, C=15)
        gates[190] = "xnor2_1", dict(A=174, B=67)
        gates[201] = "xor2_1", dict(A=67, B=174)
        netlist = generic_rewrite._graph(gates, inputs), gates, inputs, [116, 190, 201]
        label, graph, changed = next(generic_rewrite.variants(*netlist))
        self.assertEqual(label, "shared")
        self.assertEqual(changed[174][0], "a22oi_1")
        self.equivalent(assemble(netlist), assemble((graph, changed, *netlist[2:])))
        gates[201] = "and2_1", dict(A=67, B=174)
        self.assertFalse(list(generic_rewrite.variants(*netlist)))

    def test_late_operand(self):
        _, gates, inputs, outputs = network("o22ai_1")
        gates[9] = "inv_1", dict(A=8)
        gates[15] = "and2_1", dict(A=14, B=9)
        netlist = generic_rewrite._graph(gates, inputs), gates, inputs, outputs
        variants = {label: (graph, child) for label, graph, child in generic_rewrite.variants(*netlist)}
        graph, child = variants["carry"]
        self.assertEqual(child[116][1]["B"], 15)
        self.equivalent(assemble(netlist), assemble((graph, child, inputs, outputs)))

    def test_generate_and_propagate(self):
        _, gates, inputs, outputs = network("o22ai_1")
        gates[19] = "inv_1", dict(A=61)
        gates[83] = "and2_1", dict(A=57, B=19)
        netlist = generic_rewrite._graph(gates, inputs), gates, inputs, outputs
        variants = {label: (graph, child) for label, graph, child in generic_rewrite.variants(*netlist)}
        graph, child = variants["generate"]
        carry = child[174][1]
        self.assertEqual(carry["A1"], carry["A2"])
        self.assertEqual(child[carry["A1"]][0], "and2_1")
        self.assertEqual(child[112][0], "xor2_1")
        self.equivalent(assemble(netlist), assemble((graph, child, inputs, outputs)))

    def test_cut_move_and_shared_boundary(self):
        for kind in generic_rewrite.SHARED:
            for tap in (False, True):
                with self.subTest(kind=kind, tap=tap):
                    design = assemble(network(kind, tap=tap), 2, late=(112, 116, 174, 200))
                    gates, _, relays = generic_structural._data(design)
                    late = dict.fromkeys((*gates, *relays), 0)
                    candidates = dict(generic_structural._carries(design, gates, relays, late, late))
                    self.assertEqual("carry_cut" in candidates, not tap)
                    for candidate in candidates.values():
                        self.equivalent(design, candidate)

    @unittest.skipUnless(os.environ.get("SKY130HD"), "set SKY130HD to the test library directory")
    def test_liberty_variants(self):
        liberty = Path(os.environ["SKY130HD"]) / mapper.TT
        design = assemble(network("a22oi_1"), 2, late=(112, 116, 174))
        design["sha256"] = {"mapped.v": "old"}
        original = deepcopy(design)
        candidates = dict(generic_structural.variants(design, liberty=liberty))
        self.assertEqual(design, original)
        self.assertIn("pins", candidates)
        self.assertIn("size", candidates)
        self.assertIn("carry_cut", candidates)
        for candidate in candidates.values():
            self.assertNotIn("mapped.v", candidate["sha256"])
            self.equivalent(design, candidate)
