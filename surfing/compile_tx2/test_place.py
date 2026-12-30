"""Check mixed singleton and dual transmitters through placement and wire scoring."""

import json
import os
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from surfing.compile import emit
from surfing.compile_io import interface, place
from surfing.compile_rc import estimate_net, groups
from surfing.compile_route import route
from surfing.wires import build


def fanout():
    """One, two, three and four physical pairs per logical bit on the same bus."""
    bits = [0, 1, 1, 2, 2, 2, 3, 3, 3, 3]
    inputs = list(range(len(bits)))
    nodes = [{"id": 10, "op": "sxor3", "level": 1, "args": [0, 1, 3], "invert": [True, False, True]}]
    nodes.extend({"id": 11 + i, "op": "sbuf", "level": 1, "args": [i], "invert": [False]} for i in inputs)
    return {
        "name": "mixed",
        "inputs": inputs,
        "launch": list("abcd"),
        "input_bits": bits,
        "nodes": nodes,
        "outputs": [n["id"] for n in nodes],
        "output_invert": [False] * len(nodes),
        "depth": 1,
    }


class TransmitterPlacement(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.path = Path(tmp.name)
        graph = fanout()
        lower, vectors = cls.path / "mixed.json", cls.path / "mixed.hex"
        lower.write_text(json.dumps(graph))
        vectors.write_text("".join(f"{v:x} {emit.evaluate(graph, v)[1]:x}\n" for v in (0, 3, 7, 15)))
        cls.d, cls.core = route.prepare(cls.path / "core", lower, vectors)

    def test_physical_masters_and_timing(self):
        graph = self.core.graph
        self.assertEqual(graph["counts"]["surf_tx2"], 4)
        self.assertEqual(graph["counts"]["surf_tx"], 2)
        self.assertEqual(len(self.d["pins"]["leaves"][0]), 6)
        lef = (self.path / "core/cells.lef").read_text()
        for kind, source in (
            ("surf_tx2", emit.AUTO / "narrow.lef"),
            ("surf_tx", emit.AUTO / "narrow.lef"),
            ("sxor3", emit.AUTO.parent / "cell_shrink/folded.lef"),
        ):
            self.assertEqual(build.macro_text(lef, kind), build.macro_text(source.read_text(), kind))
        timing = groups(self.core)["timing"]
        self.assertCountEqual([n for bank in timing.values() for n in bank], [f"t{i}" for i in range(21)])
        for tx, ids in enumerate(self.d["groups"]):
            conn = graph["cells"][f"xtx{tx}"][1]
            for i in ids:
                self.assertIn(f"t{i}", timing[conn["launch"]])
                for net in emit.rail(i):
                    self.assertEqual(estimate_net(self.core, net)["class"], "transmitter")
        self.assertEqual(graph["nets"]["d3"], {"d3": "output", "xtx4:d": "input", "xtx5:d": "input"})

    def test_wrong_pair_and_launch(self):
        graph = deepcopy(self.core.graph)
        graph["cells"]["xtx1"][1]["f1"] = "n1"
        with self.assertRaisesRegex(ValueError, "rail polarity"):
            route.connected(self.d, graph)
        graph = deepcopy(self.core.graph)
        graph["cells"]["xtx4"][1]["d"] = "d1"
        with self.assertRaisesRegex(ValueError, "wrong input port"):
            route.connected(self.d, graph)
        graph = deepcopy(self.core.graph)
        graph["branches"]["f6"][1] = "xtx5:launch"
        with self.assertRaisesRegex(ValueError, "pulse level"):
            route.connected(self.d, graph)

    def test_registered_logical_width(self):
        attached = interface.attach(self.d, self.core.graph)
        mixed, _, _ = place.banks(self.core, attached)
        self.assertEqual(mixed.graph["counts"][interface.HD + "dlxtn_1"], 4)
        self.assertEqual(
            mixed.graph["nets"]["d3"], {"xboost3:Y": "output", "xtx4:d": "input", "xtx5:d": "input"}
        )
        self.assertEqual({k for k in mixed.ports if k.startswith("ext")}, {f"ext{i}" for i in range(4)})
        if os.environ.get("SKY130HD"):
            graph = place.prepare(self.path / "registered", self.d, self.core)
            self.assertEqual(graph["cells"], mixed.graph["cells"])
            self.assertEqual(graph["counts"]["surf_tx2"], 4)

    def test_early_capture(self):
        graph = {
            "name": "early",
            "inputs": [0, 1],
            "input_bits": [0, 0],
            "launch": ["a"],
            "nodes": [
                {"id": 2, "level": 1, "op": "sand", "args": [0, 1], "invert": [False, False]},
                {"id": 3, "level": 2, "op": "sbuf", "args": [2], "invert": [False]},
                {"id": 4, "level": 3, "op": "sbuf", "args": [3], "invert": [False]},
            ],
            "depth": 3,
            "capture_lead": 2,
            "outputs": [2, 4],
            "output_invert": [True, False],
        }
        lower, vectors = self.path / "early.json", self.path / "early.hex"
        lower.write_text(json.dumps(graph))
        vectors.write_text("0 1\n1 2\n")
        with patch.object(route.Seed, "refine"):
            d, core = route.prepare(self.path / "early", lower, vectors)
        self.assertEqual(core.graph["cells"]["xrx0"][1]["one"], "n2")
        self.assertEqual(core.graph["cells"]["xrx1"][1]["one"], "t4")
        self.assertEqual(len(core.graph["nets"]["t2"]), 3)
        self.assertNotIn("alternate_sha256", core.graph)
        mixed, _, _ = place.banks(core, interface.attach(d, core.graph))
        self.assertEqual(mixed.graph["counts"][interface.HD + "dfxtp_1"], 2)
