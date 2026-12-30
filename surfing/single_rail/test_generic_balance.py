"""Check mixed data delays, load isolation and timing after drive changes."""

from copy import deepcopy
import os
from pathlib import Path
import unittest

import networkx as nx

from surfing.single_rail import generic_balance as balance
from surfing.single_rail import generic_cost, generic_proof, map as mapper, sizes


def fixture(banks, *, bypass):
    """A shared input feeds nine gates. A second output can bypass the chain."""
    inputs = [0, 1, 2]
    graph = nx.DiGraph()
    graph.add_nodes_from(inputs)
    gates, assignment = {}, dict.fromkeys(inputs, 0)
    source = 0
    for index in range(9):
        target = index + len(inputs)
        gates[target] = "xor2_1", dict(A=source, B=1)
        assignment[target] = index * banks // 9
        graph.add_edges_from([(source, target), (1, target)])
        source = target
    outputs = [source, 2]
    if not bypass:
        gates[source + 1] = "nand2_1", dict(A=source, B=2)
        assignment[source + 1] = banks - 1
        graph.add_edges_from([(source, source + 1), (2, source + 1)])
        outputs = [source + 1]
    interface = dict(inputs=["left", "select_bit", "right"], outputs=["result", "copy"][:len(outputs)])
    return mapper.assemble(graph, gates, inputs, outputs, banks, None, pulse=True,
                           assignment=assignment, interface=interface)


class BranchTest(unittest.TestCase):
    def test_choose_mixed_chain_within_budget(self):
        steps = {balance.LONG: 530, balance.SHORT: 240}
        areas = dict.fromkeys(steps, 10)
        self.assertEqual(balance._chain(740, 800, steps, areas, 20), (balance.LONG, balance.SHORT))
        self.assertEqual(balance._chain(740, 800, steps, areas, 10), (balance.LONG,))
        self.assertEqual(balance._chain(740, 500, steps, areas, 20), (balance.SHORT, balance.SHORT))
        self.assertEqual(balance._chain(740, 239, steps, areas, 20), ())
        self.assertEqual(balance._chain(0, 800, steps, areas, 20), ())

    def test_only_pad_short_input_of_reconvergent_gate(self):
        gate = dict(name="gate", type="nand2_1", stage=0, pins=dict(A="slow", B="fast", Y="data"))
        relay = dict(name="capture", type=mapper.RELAY, stage=0, pins=dict(D="data", X="result"))
        paths = {"gate": dict(A=(360, 440, 360, 440), B=(90, 120, 90, 120))}
        steps = dict.fromkeys([("gate", "A"), ("gate", "B"), ("capture", "D")],
                              {balance.LONG: 530, balance.SHORT: 240})
        window = {"capture": balance._Window(210, 0, float("inf"))}
        edits, _ = balance._pad(dict(cells=[gate, relay]), window, paths, steps,
                                {balance.LONG: 10, balance.SHORT: 10}, 20, False)
        self.assertEqual(edits, [dict(sink="gate/B", count=1, cell=balance.SHORT)])

    def test_limit_and_budget_validation(self):
        self.assertEqual(list(balance.variants({}, limit=0)), [])
        with self.assertRaisesRegex(ValueError, "variant limit"):
            list(balance.variants({}, limit=-1))
        with self.assertRaisesRegex(ValueError, "area limit"):
            list(balance.variants({}, area_limit=float("inf")))

    def test_each_edit_preserves_other_loads_on_the_same_driver(self):
        design = fixture(1, bypass=False)
        gates = [cell for cell in design["cells"] if cell["type"] == "xor2_1"]
        edits = [dict(sink=cell["name"] + "/B", count=1, cell=balance.LONG) for cell in gates[:3]]
        edits.append(dict(sink=gates[0]["name"] + "/B", count=1, cell=balance.SHORT))
        child = balance._apply(design, edits, {})
        generic_proof.check(child)
        drivers = {cell["pins"][mapper.output_pin(cell["type"])]: cell for cell in child["cells"]}
        branches = [cell["pins"]["B"] for cell in child["cells"] if cell["type"] == "xor2_1"]
        self.assertEqual(len(set(branches[:3])), 3)
        for net in branches[1:3]:
            self.assertEqual(drivers[net]["type"], balance.LONG)
            self.assertEqual(drivers[net]["pins"]["A"], "select_bit")
        self.assertEqual(drivers[branches[0]]["type"], balance.SHORT)
        prefix = drivers[branches[0]]["pins"]["A"]
        self.assertEqual(drivers[prefix]["type"], balance.LONG)
        self.assertEqual(drivers[prefix]["pins"]["A"], "select_bit")
        self.assertEqual(branches[3:], ["select_bit"] * (len(gates) - 3))


class LibraryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.liberty = Path(os.getenv("SKY130HD", generic_cost.route.OPENROAD / "test/sky130hd")) / mapper.TT
        if not cls.liberty.is_file():
            raise unittest.SkipTest("requires the TT Liberty")

    def test_gate_branch_preserves_shared_inputs(self):
        design = fixture(1, bypass=False)
        original = deepcopy(design)
        children = dict(balance.variants(design, liberty=self.liberty))
        self.assertEqual(children, dict(balance.variants(design, liberty=self.liberty)))
        self.assertEqual(design, original)
        self.assertTrue(children)
        self.assertLessEqual(len(children), 8)
        first = next(iter(children.values()))
        generic_proof.check(first)
        drivers = {cell["pins"][mapper.output_pin(cell["type"])]: cell for cell in first["cells"]}
        gate = next(cell for cell in first["cells"] if cell["type"] == "nand2_1")
        self.assertIn(drivers[gate["pins"]["B"]]["type"], mapper.DELAYS)
        self.assertTrue(any(cell["pins"].get("B") == "select_bit" for cell in first["cells"]))
        for word in range(8):
            self.assertEqual(mapper.evaluate(first, word), mapper.evaluate(design, word))

    def test_multiple_banks_and_direct_bypass(self):
        design = fixture(3, bypass=True)
        design["sha256"] = {"mapped.v": "parent"}
        base = generic_cost.estimate(design, liberty=self.liberty)
        bounds = generic_cost.timing(design, liberty=self.liberty)
        limit = base["area_um2"] * 1.25
        proposals = dict(balance.variants(design, liberty=self.liberty, bounds=bounds, area_limit=limit))
        self.assertTrue(any(label.startswith("endpoint_") for label in proposals))
        self.assertTrue(any(any(c["type"] in sizes.BASE for c in child["cells"])
                            for child in proposals.values()))
        periods = []
        for child in proposals.values():
            generic_proof.check(child)
            self.assertNotIn("mapped.v", child["sha256"])
            self.assertEqual(child["banks"], design["banks"])
            score = generic_cost.estimate(child, liberty=self.liberty)
            self.assertLessEqual(score["area_um2"], limit)
            periods.append(score["static_period_ps"])
            for word in range(8):
                self.assertEqual(mapper.evaluate(child, word), mapper.evaluate(design, word))
        self.assertLess(min(periods), base["static_period_ps"])
        self.assertFalse(list(balance.variants(design, liberty=self.liberty, area_limit=1)))
        self.assertEqual(len(list(balance.variants(design, liberty=self.liberty, limit=1))), 1)

    def test_reject_wrong_relay_coverage(self):
        design = fixture(2, bypass=True)
        bounds = generic_cost.timing(design, liberty=self.liberty)
        bounds[0]["relays"].pop()
        with self.assertRaisesRegex(ValueError, "one timing row"):
            list(balance.variants(design, liberty=self.liberty, bounds=bounds))


if __name__ == "__main__":
    unittest.main()
