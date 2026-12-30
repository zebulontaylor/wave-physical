"""Check native placement scores against the Python model before and after moves."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.compile_rc import score
from surfing.compile_route import optimizer, partition, spread
from surfing.compile_route.place import Seed
from surfing.compile_route.planner import legal
from surfing.compile_route.route import prepare, write
from surfing.compile_route.sweep import batches


class ScoreBatches(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # One receiver per bit shares a clear net. The extra output exercises a
        # two-sink rail pair and the mirrored terminal of an inverting receiver.
        width = 17
        outputs = list(range(width, 2*width))
        graph = dict(name="copy", depth=1, inputs=list(range(width)),
                     outputs=[width, *outputs], output_invert=[True]+[False]*width,
                     nodes=[dict(id=i+width, level=1, op="sbuf", args=[i], invert=[False])
                            for i in range(width)])
        with TemporaryDirectory() as tmp, patch.object(Seed, "refine"):
            root = Path(tmp)
            write(root/"graph.json", graph)
            (root/"train.hex").write_text("0 1\n1 2\n")
            _, cls.seed = prepare(root/"out", root/"graph.json", root/"train.hex", weak=True)

    def check_scores(self, costs, weight):
        layout = costs.layout
        order = sorted(layout.instances.keys() - layout.fixed)
        with batches(costs, weight) as accelerated:
            def checked(proposals):
                values = accelerated(proposals)
                for proposal, result in zip(proposals, values, strict=True):
                    trial = optimizer._trial(layout, costs, weight, proposal)
                    self.assertEqual(result, None if trial is None else trial[0], proposal)
                return values

            baseline = deepcopy(costs, {id(costs.leaves): frozenset(costs.leaves)})
            expected = optimizer._search(baseline.layout, optimizer.Sites(baseline.layout),
                                         baseline, weight, order)
            observed = optimizer._search(layout, optimizer.Sites(layout), costs, weight, order, checked)
        self.assertEqual(expected, observed)
        self.assertGreater(observed["moves"] + observed["swaps"], 0)
        self.assertEqual(layout.tcl(), baseline.layout.tcl())
        self.assertEqual(costs.bins, baseline.bins)
        self.assertEqual(costs.row, baseline.row)
        self.assertEqual(score(layout), score(baseline.layout))
        self.assertEqual(spread.pressure(layout), spread.pressure(baseline.layout))
        legal(layout, self.seed)

    def test_rc_with_ports_at_the_die_edge(self):
        costs = optimizer.Costs(deepcopy(self.seed))
        self.assertTrue(any(min(pos) < 0 for pos in costs.bins))
        self.check_scores(costs, 1e-4)

    def test_grid_costs(self):
        costs = spread.GridCosts(deepcopy(self.seed))
        start = score(self.seed)
        costs.limits.update(max=start["peak_ff"], ohm=start["max_res_ohm"])
        self.check_scores(costs, 1e-6)

    def test_partition_and_measured_load_limits(self):
        regions = partition.blocks(self.seed, 37)
        for measured in (None, {"t0": {"cap_ff": 200}}):
            with self.subTest(measured=measured):
                costs = partition.Limits(deepcopy(self.seed), regions, measured)
                self.assertEqual(bool(costs.focus), bool(measured))
                self.check_scores(costs, 2e-6)

    def test_corrupt_winning_score_cannot_commit(self):
        layout = deepcopy(self.seed)
        costs = optimizer.Costs(layout)
        sites = optimizer.Sites(layout)
        name = min(layout.instances.keys() - layout.fixed)
        with self.assertRaisesRegex(ValueError, "inconsistent placement score"):
            optimizer._search(layout, sites, costs, 1e-4, [name], lambda trials: [-1e20]*len(trials))
        self.assertEqual(layout.tcl(), self.seed.tcl())
        self.assertEqual(sites.rows, optimizer.Sites(self.seed).rows)
