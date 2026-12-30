"""Exercise mixed delay choices and guard checks on both sides of a relay."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from surfing.single_rail import balance, map as mapper, mixed_balance as mixed, moves


def bypass(name):
    """A relay driven directly by a launch, with no logic in its cone."""
    sink = name + "/D"
    launch = {("a", edge): (0, 0) for edge in balance.EDGES}
    inputs = {(sink, edge): [balance.Arc(("a", edge), sink, 0, 0)] for edge in balance.EDGES}
    return balance.Graph(name, launch, inputs, {}, dict.fromkeys(inputs, (0, 0, 0)), 0)


class MixedBalanceTest(unittest.TestCase):
    def test_exchange_cells_between_banks(self):
        graphs = [bypass("l0"), bypass("l1")]
        original = {"l0/D": [moves.SHORT], "l1/D": [moves.LONG]}
        slacks = [{"l0/D": dict(setup=350, hold=-250)},
                  {"l1/D": dict(setup=-260, hold=350, clear=40)}]
        # Padding just the first bank would exceed the two-cell budget.
        new = mixed._solve(graphs, original, slacks, 2, 1000, 3)
        self.assertEqual(new, {"l0/D": [moves.LONG], "l1/D": [moves.SHORT]})
        self.assertIsNone(mixed._solve(graphs, original, slacks, 1, 1000, 3))

    def test_shortcut_and_shared_fanout(self):
        graph = bypass("l0")
        graph.launch.update({("b", edge): (0, 0) for edge in balance.EDGES})
        graph.guard["g/X"] = 0
        for edge in balance.EDGES:
            graph.inputs["g/X", edge] = [
                balance.Arc(("a", edge), "g/A", 10, 20),
                balance.Arc(("b", edge), "g/B", 100, 400),
            ]
            for pin in ("l0/D", "l1/D"):
                graph.inputs[pin, edge] = [balance.Arc(("g/X", edge), pin, 0, 0)]
                graph.endpoints[pin, edge] = (0, 0, 0)
        slack = {"l0/D": dict(setup=5, hold=-60), "l1/D": dict(setup=1, hold=1)}
        new = mixed._solve([graph], {}, [slack], 1, 1000, 3)
        self.assertEqual(new, {"g/A": [moves.SHORT]})
        # Shortening the second path's late arrival makes g/A a setup risk.
        for edge in balance.EDGES:
            graph.inputs["g/X", edge][1] = balance.Arc(("b", edge), "g/B", 100, 120)
        self.assertIsNone(mixed._solve([graph], {}, [slack], 1, 1000, 3))

    def test_clear_and_guard_are_independent_limits(self):
        graph = bypass("l1")
        schedule = dict(guard_ps=20, stages=[dict(relays=[
            dict(name="l1", slack_ps=dict(hold=-40, setup=300, clear=248))])])
        rows = mixed._feedback([graph], schedule, 30)
        self.assertEqual(rows[0]["l1/D"], dict(hold=-50, setup=290, clear=238))
        # The rising edge is slower than the falling edge on the short cell.
        self.assertIsNone(mixed._solve([graph], {}, rows, 1, 1000, 3))
        self.assertEqual(mixed._solve([graph], {}, mixed._feedback([graph], schedule, 20),
                                     1, 1000, 3), {"l1/D": [moves.SHORT]})

    def test_expected_coverage_and_holdout(self):
        graph = bypass("l0")
        row = dict(name="l0", slack_ps=dict(setup=100, hold=100))
        for relays in ([], [row, row], [dict(row, name="l1")]):
            with self.assertRaises(ValueError):
                mixed._feedback([graph], dict(stages=[dict(relays=relays)]), 30)
        with self.assertRaisesRegex(ValueError, "reserved"):
            mixed.trace_slacks([Path("holdout")])

    def test_paired_projection_uses_early_reset_and_late_settling(self):
        old = dict(name="l1", first_ps=20, reset_first_ps=30, settled_ps=60,
                   reset_settled_ps=90, eval_opening_ps=10, eval_closing_ps=40)
        new = dict(old, first_ps=80, reset_first_ps=25, settled_ps=65,
                   reset_settled_ps=113, eval_opening_ps=11, eval_closing_ps=42)
        slack = {"l1/D": dict(setup=12, hold=12, clear=20)}
        after = mixed._paired_projection(dict(relays=[old]), dict(relays=[new]), slack, False)
        self.assertEqual(after["l1/D"], dict(setup=8, hold=5, clear=-2))

    @unittest.skipUnless(os.environ.get("SKY130HD"), "set SKY130HD to the TT library directory")
    def test_padded_dot(self):
        from surfing.single_rail import optimize

        liberty = Path(os.environ["SKY130HD"]) / mapper.TT
        with TemporaryDirectory() as tmp:
            source, out = Path(tmp) / "source", Path(tmp) / "out"
            optimize.seed(source)
            for feedback in ({}, {"mapped_sha256": "stale"}):
                with self.assertRaisesRegex(ValueError, "another mapping"):
                    mixed.propose(source, feedback, liberty)
            move = mixed.propose(source, None, liberty, time_limit=10)
            self.assertGreater(len(move["moves"]), 1)
            with self.assertRaisesRegex(ValueError, "every bank"):
                mixed.apply(source, out, liberty, dict(move, slacks=move["slacks"][:1]))
            with self.assertRaisesRegex(ValueError, "invalid data slacks"):
                mixed.apply(source, out, liberty, dict(move, slacks=[{"l0/D": {"setup": 1}}, {}]))
            result = mixed.apply(source, out, liberty, move)
            self.assertLessEqual(result["area_um2"], mixed.AREA_LIMIT)
            self.assertIn("Networks are equivalent.", (out / "cec.log").read_text())
            self.assertEqual(json.loads((out / "schedule.json").read_text())["mapped_sha256"],
                             result["mapped_sha256"])
            self.assertLessEqual(result["mixed"]["ideal_min_period_ps"],
                                 result["mixed"]["original_ideal_min_period_ps"])
            for stage in result["mixed"]["windows"]:
                for name in ("projected_slack_ps", "paired_slack_ps"):
                    self.assertTrue(all(min(row.values()) >= 0 for row in stage[name].values()))
            with self.assertRaisesRegex(ValueError, "different mapping"):
                mixed.apply(out, Path(tmp) / "retry", liberty, move)


if __name__ == "__main__":
    unittest.main()
