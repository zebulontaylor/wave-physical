"""Check spread geometry, pressure accounting and reported tradeoffs."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from surfing.compile_route.planner import legal
from surfing.compile_route.ranking import read
from surfing.compile_route.route import prepare, write
from surfing.compile_route.spread import GRID, choose, footprint, warp
from surfing.compile_route.test_route import parity


class Spread(unittest.TestCase):
    def test_box_pressure_conserves_cuts(self):
        boxes = footprint([(0, 0), (2 * GRID, GRID), (GRID, 0)])
        self.assertEqual(len(boxes), 6)
        self.assertEqual(sum(boxes.values()), 3)
        self.assertEqual(footprint([(0, 0), (GRID - 1, 1)]), {(0, 0): 0})

    def test_cumulative_coordinates(self):
        source = {"a": 0, "b": 0, "c": 1}
        masses = {"a": 2, "b": 1, "c": 1}
        self.assertEqual(warp(source, 0, 100, masses, 1), {"a": 37.5, "b": 37.5, "c": 87.5})
        self.assertEqual(warp(source, 0, 100, masses, 0), source)

    def test_hold_timing_anchors(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            write(path / "graph.json", parity())
            (path / "train.hex").write_text("0 0\n1 1\n7 1\n")
            _, seed = prepare(path / "out", path / "graph.json", path / "train.hex")
            old = seed.tcl()
            first, stats = choose(seed)
            second, repeat = choose(seed)
            legal(first, seed)
            self.assertEqual(first.tcl(), second.tcl())
            self.assertEqual(stats, repeat)
            self.assertEqual(seed.tcl(), old)

    def test_archive_spread_selection(self):
        root = Path(__file__).resolve().parent / "evidence/spread"
        for case in ("dot4_38", "rv32_37", "rv32_38"):
            d = read(root / f"{case}.json")
            self.assertEqual(d["selected"], "spread")
            self.assertLess(d["after"]["highest_five_percent_mean"], d["before"]["highest_five_percent_mean"])
            self.assertLessEqual(d["candidate"]["peak_ff"], 1.3 * d["initial"]["peak_ff"])
            self.assertLessEqual(d["candidate"]["length_um"], 1.2 * d["initial"]["length_um"])
