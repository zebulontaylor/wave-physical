"""Keep measured rates separate from estimates that reuse a clock boundary."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.area.fanout import load
from surfing.area.folded import report


class FoldedArea(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load("area/folded.json")

    def test_replay(self):
        self.assertEqual(report(), self.data)

    def test_timing_scope(self):
        cases = self.data["capture"]
        self.assertEqual(cases["registered-tile-640"]["hold_misses"], [0, 10, 20, 30])
        self.assertFalse(cases["registered-tile-640"]["passed"])
        self.assertTrue(cases["registered-tile"]["passed"])
        self.assertEqual(cases["registered-tile"]["launches"], 6)
        self.assertEqual(self.data["registered"]["period_ps"], 624)
        self.assertEqual(self.data["folded_dot"]["640"]["common_read_ps"], [])
        self.assertEqual(self.data["folded_dot"]["680"]["common_read_ps"], [1960])
        for row in self.data["tiles"].values():
            self.assertNotIn("relative_density", row)
            self.assertNotIn("period_ps", row)

    def test_one_boundary_for_four_dots(self):
        self.assertEqual(sum(self.data["split_counts"].values()), 328)
        tiles = self.data["tiles"]
        for name, dot in self.data["dots"].items():
            core = 4*dot["occupied_um2"]
            self.assertAlmostEqual(tiles[name]["occupied_um2"], core)
            self.assertAlmostEqual(tiles[name+"_split"]["occupied_um2"], core+5044.8384)
        self.assertNotIn("rows_um2", tiles["factor_folded_split"])
        self.assertAlmostEqual(tiles["cut2_folded_split"]["rows_um2"], 578*110*1.2512)

    def test_relative_density(self):
        tile = self.data["registered"]
        for name, ref in load("area/powered.json")["controls"].items():
            for kind, ratio in tile["relative_density"][name].items():
                key = kind+"_um2"
                self.assertAlmostEqual(ratio, ref["period_ps"]*ref[key]/(624*tile[key]), delta=.00005)
