"""Check shared cut wires and the arithmetic of the compiled dot product."""

import json
import os
from pathlib import Path
import random
import tempfile
import unittest

import networkx as nx

from surfing.single_rail import map as mapper


class CutTest(unittest.TestCase):
    def test_shared_fanout_and_passthrough(self):
        # Both branches need the same early result in the last stage.
        graph = nx.DiGraph([(0, 1), (1, 2), (2, 3), (1, 3), (1, 4), (2, 4)])
        gates = {
            1: ("inv_1", {"A": 0}),
            2: ("inv_1", {"A": 1}),
            3: ("xor2_1", {"A": 1, "B": 2}),
            4: ("and2_1", {"A": 1, "B": 2}),
        }
        design = mapper.assemble(graph, gates, [0], [3, 4], 3, 1)
        self.assertEqual([bank["latches"] for bank in design["banks"]], [1, 2, 2])
        for word in (0, 1):
            bits = mapper.evaluate(design, word)
            self.assertEqual((bits["l2_3"], bits["l2_4"]), (1, 0))

    def test_depth_limit(self):
        graph = nx.path_graph(6, create_using=nx.DiGraph)
        with self.assertRaisesRegex(ValueError, "at least 5 levels"):
            mapper.cut(graph, 2, 2)


@unittest.skipUnless(os.environ.get("SKY130HD"), "set SKY130HD to the OpenROAD test library directory")
class DotTest(unittest.TestCase):
    def test_mapped_dot(self):
        for pulse in (False, True):
            with self.subTest(pulse=pulse):
                self.check_dot(pulse)

    def check_dot(self, pulse):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            mapper.compile_dot(out, Path(os.environ["SKY130HD"]) / mapper.TT, 3, pulse=pulse)
            design = json.loads((out / "design.json").read_text())
            self.assertIn("Networks are equivalent.", (out / "cec.log").read_text())
            boundary = mapper.RELAY if pulse else mapper.LATCH
            pin = mapper.output_pin(boundary)
            cells = [c for c in design["cells"] if c["type"] == boundary]
            outputs = {c["pins"][pin]: c["name"] for c in cells}
            if pulse:
                self.check_trees(design, cells)
            rng = random.Random(1)
            for word in [0, 0xffffffff, *(rng.getrandbits(32) for _ in range(64))]:
                bits = mapper.evaluate(design, word)
                actual = sum(bits[outputs[net]] << i for i, net in enumerate(design["outputs"]))
                expected = sum(((word >> i) & 15) * ((word >> (16 + i)) & 15) for i in range(0, 16, 4))
                self.assertEqual(actual, expected)

    def check_trees(self, design, relays):
        drivers = {cell["pins"]["X"]: cell["pins"]["A"] for cell in design["cells"]
                   if cell["type"] == mapper.BUFFER}
        for relay in relays:
            for pin, group in (("E", "evaluates"), ("FAST", "phases")):
                leaf = relay["pins"][pin]
                self.assertEqual(drivers[drivers[leaf]], design[group][relay["stage"]])
