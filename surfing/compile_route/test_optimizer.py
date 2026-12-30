"""Check local exchanges and RC changes without routing."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from surfing.compile_rc import score
from surfing.grouping.group import Placement
from surfing.pack_rows.place import DX, DY
from surfing.compile_route.optimizer import Costs, Sites, optimize
from surfing.compile_route.place import read
from surfing.compile_route.route import prepare, placement_report
from surfing.compile_route.test_route import parity


class ExchangeTest(unittest.TestCase):
    def setUp(self):
        p = Placement.__new__(Placement)
        p.rows = [(0, 0, "N", 21, DX), (0, DY, "FS", 21, DX)]
        p.lef = {k: (w * DX, DY, {}) for k, w in zip("abcde", (5, 4, 7, 3, 5))}
        p.graph = {"cells": {k: [k, {}] for k in p.lef}}
        p.instances = {"a": (0, 0, "N"), "b": (5*DX, 0, "FN"), "c": (14*DX, 0, "N"),
                       "d": (2*DX, DY, "S"), "e": (11*DX, DY, "FS")}
        p.fixed = {"c"}
        self.layout = p

    def test_adjacent_exchange(self):
        sites = Sites(self.layout)
        self.assertEqual(sites.exchange("a", "b"), ((4*DX, 0), (0, 0)))
        self.assertEqual(sites.exchange("b", "a"), ((0, 0), (4*DX, 0)))

    def test_legal_candidates(self):
        p = self.layout
        sites = Sites(p)
        for name in sorted(p.instances.keys() - p.fixed):
            for tx in (-DX, 3*DX, 11*DX, 22*DX):
                for proposal in sites.candidates(name, tx, DY):
                    self.assertFalse(set(proposal) & p.fixed)
                    old = {k: p.instances[k] for k in proposal}
                    sites.move(proposal)
                    self.assertEqual(sites.rows, Sites(p).rows)
                    sites.move(old)
                    self.assertEqual(sites.rows, Sites(p).rows)

    def test_stranded_site_rejected(self):
        self.layout.instances["b"] = (6*DX, 0, "N")
        with self.assertRaisesRegex(ValueError, "one-site gap"):
            Sites(self.layout)


class PlacementTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with TemporaryDirectory() as work:
            root = Path(work)
            lower, vectors = root/"odd.json", root/"odd.hex"
            lower.write_text(json.dumps(parity()))
            vectors.write_text("0 0\n1 1\n7 1\n")
            _, cls.fresh = prepare(root/"odd", lower, vectors)
            cls.loaded = read(root/"odd")

    def test_reproducible_legal_improvement(self):
        a, b = deepcopy(self.fresh), deepcopy(self.loaded)
        stats = optimize(a, score=score)
        self.assertEqual(stats, optimize(b, score=score))
        self.assertEqual(a.tcl(), b.tcl())
        self.assertEqual(a.graph, self.fresh.graph)
        self.assertEqual(a.rows, self.fresh.rows)
        self.assertEqual(a.fixed, self.fresh.fixed)
        for name in a.fixed:
            self.assertEqual(a.instances[name], self.fresh.instances[name])
        placement_report(a)
        self.assertTrue(stats["accepted"])
        self.assertEqual(stats["after"], score(a))
        self.assertLess(stats["after"]["cost"], stats["before"]["cost"])
        for key in ("rail_ff", "pair_ff", "leaf_ff", "rail_ohm"):
            self.assertLessEqual(stats["demand_after"][key], stats["demand_before"][key])
        json.dumps(stats, allow_nan=False)

    def test_incremental_costs(self):
        p = deepcopy(self.fresh)
        sites = Sites(p)
        costs = Costs(p)
        count = 0
        for k in sorted(p.instances.keys() - p.fixed):
            for proposal in sites.candidates(k, *costs.target(k)):
                old = {n: p.instances[n] for n in proposal}
                before = score(p)["cost"]
                p.instances.update(proposal)
                change = costs.evaluate(proposal, 0.)
                after = score(p)["cost"]
                p.instances.update(old)
                if change is None:
                    continue
                self.assertAlmostEqual(change[0], after - before)
                sites.move(proposal)
                costs.apply(change)
                rebuilt = Costs(p)
                self.assertEqual(costs.row, rebuilt.row)
                for key in costs.bins.keys() | rebuilt.bins.keys():
                    self.assertAlmostEqual(costs.bins[key], rebuilt.bins[key])
                self.assertAlmostEqual(sum(costs.bins.values()), score(p)["length_um"])
                count += 1
                break
        self.assertGreater(count, 0)

    def test_authoritative_score_can_veto(self):
        p = deepcopy(self.fresh)
        stats = optimize(p, score=lambda plan: {"cost": float(plan.tcl() != self.fresh.tcl())})
        self.assertFalse(stats["accepted"])
        self.assertEqual(p.tcl(), self.fresh.tcl())


if __name__ == "__main__":
    unittest.main()
