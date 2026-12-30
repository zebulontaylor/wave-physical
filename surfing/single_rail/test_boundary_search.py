"""Check relay crossings, retiming and proof inputs for dot4 cuts."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import networkx as nx

from surfing.single_rail import boundary_search, cut_search, map as mapper, optimize, retime


class CutTest(unittest.TestCase):
    def test_shared_launch_and_bypass(self):
        graph = nx.DiGraph([(0, 1), (1, 2), (1, 3), (2, 4), (3, 4)])
        windows = {(n, n): (0, 0) for n in graph}
        windows.update({(0, 1): (20, 40), (1, 2): (15, 60), (1, 3): (35, 45),
                        (1, 4): (75, 95), (2, 4): (60, 85), (3, 4): (40, 50)})
        assignment = {0: 0, 1: 0, 2: 1, 3: 2, 4: 2}
        banks = cut_search.bank_windows(graph, windows, assignment, 3)
        self.assertEqual(banks, [{1: (20, 40)}, {1: (0, 0), 2: (15, 60)}, {4: (60, 95)}])
        moves = list(cut_search.retimings(graph, assignment, 3))
        self.assertEqual(moves, [{**assignment, 1: 1}, {**assignment, 2: 0},
                                 {**assignment, 2: 2}, {**assignment, 3: 1}])
        with self.assertRaisesRegex(ValueError, "invalid bank assignment"):
            cut_search.bank_windows(graph, windows, {**assignment, 4: 1}, 3)

    def test_per_bank_targets(self):
        graph = nx.path_graph(4, create_using=nx.DiGraph)
        delays = (10, 90, 10)
        windows = {(i, j): (sum(delays[i:j]),) * 2 for i in graph for j in range(i, 4)}
        for targets, expected in [((100, 0), [0, 0, 0, 1]), ((0, 100), [0, 0, 1, 1])]:
            assignment = cut_search.cut(graph, windows, (100, 100), early_ps=targets, weight=1)
            self.assertEqual(list(assignment.values()), expected)
        with self.assertRaisesRegex(ValueError, "positive budgets"):
            cut_search.cut(graph, windows, (100, 100), early_ps=(0, 0, 0))

    @unittest.skipUnless(os.environ.get("SKY130HD"), "set SKY130HD to the test library directory")
    def test_recut_proof_and_stale_input(self):
        liberty = Path(os.environ["SKY130HD"]) / mapper.TT
        with TemporaryDirectory() as tmp:
            source, out = Path(tmp) / "p24", Path(tmp) / "cuts"
            optimize.seed(source)
            report = boundary_search.generate(out, liberty, 1, source=source, budgets=[(1900, 900)])
            row, = report["variants"]
            folder = out / row["variant"]
            self.assertLessEqual(row["area_um2"], 2321)
            self.assertNotEqual(row["mapped_sha256"], report["source_sha256"])
            self.assertEqual(row["mapped_sha256"], retime.digest(folder / "mapped.v"))
            self.assertEqual(row["spef_sha256"], retime.digest(folder / "estimated.spef"))
            self.assertEqual(optimize.score(folder, liberty)["min_period_ps"], row["min_period_ps"])
            self.assertIn("Networks are equivalent", (folder / "cec.log").read_text())
            for stage, budget in zip(row["stages"], row["budget_ps"]):
                self.assertLessEqual(stage["before"]["late_ps"], budget)
            balance = json.loads((folder / "balance.json").read_text())
            self.assertEqual(balance["mapped_sha256"], row["mapped_sha256"])
            (source / "mapped.v").write_text("stale")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                boundary_search.read_source(source, liberty)


if __name__ == "__main__":
    unittest.main()
