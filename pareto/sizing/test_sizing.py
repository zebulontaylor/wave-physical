"""Offline checks for the shared-size search and its archived plans."""

from pathlib import Path
import unittest

from extract import EDA, KINDS, PREFIX, classes, read
from search import replicated, report
from balance.graph import Arc, Graph
from balance.mixed import pulse_bound

HERE = Path(__file__).resolve().parent


def example():
    launch = {("q", "rise"): (5, 15), ("q", "fall"): (17, 25)}
    inputs = {
        ("y", "rise"): [Arc(("q", "rise"), "x/a", 19, 80),
                        Arc(("q", "fall"), "x/a", 4, 22)],
        ("y", "fall"): [Arc(("q", "rise"), "x/a", 25, 37),
                        Arc(("q", "fall"), "x/a", 31, 59)],
        ("d", "rise"): [Arc(("y", "rise"), "d", 2, 5)],
        ("d", "fall"): [Arc(("y", "fall"), "d", 3, 4)],
    }
    ends = {("d", "rise"): (13, 10, -1), ("d", "fall"): (13, 9, 4)}
    return Graph("tt", launch, inputs, {"y": 20}, ends, 20)


class SizingTest(unittest.TestCase):
    def test_branch_pulse_bound(self):
        for g in [example(), example().edited([("d", 2, dict(rise=345, fall=40))])]:
            base, = report(g, {}, 3)
            self.assertEqual(int(base["pulse_ps"]) + 1, pulse_bound(g)["min_period_ps"])
            times = g.arrivals([])
            self.assertEqual(base["lower_ps"], max(
                (times[v][1] - clk + setup + 20) / 3 for v, (clk, setup, _) in g.endpoints.items()))
            self.assertEqual(base["upper_ps"], min(
                (times[v][0] - clk - hold - 20) / 2 for v, (clk, _, hold) in g.endpoints.items()))

    def test_arcs_include_source_loading(self):
        changes = [["clk", "q", "Reg Clk to Q", "^", "^", 4, 5],
                   ["q", "x/a", "wire", "^", "^", 0, 2],
                   ["x/a", "y", "combinational", "^", "^", -5, -10]]
        base, changed = report(example(), {"d00_x": dict(changes=changes)}, 2)
        self.assertEqual(base["lower_ps"], 58.5)
        self.assertEqual(changed["lower_ps"], 57)
        self.assertEqual(changed["pulse_ps"], (25 - 9) + (80 + 2 - 10) + 20)

    def test_shared_driver_forces_separate_batches(self):
        def gate(a, y):
            return dict(type=PREFIX + "and2_1", connections=dict(A=[a], X=[y]),
                        port_directions=dict(A="input", X="output"))
        groups = classes({"p": gate(1, 2), "a": gate(2, 3), "b": gate(2, 4), "c": gate(5, 6)})
        self.assertEqual(len(groups), 3)
        self.assertIn("c", groups[0])
        self.assertFalse(any("a" in g and "b" in g for g in groups))

    def test_missing_or_different_replica(self):
        sizes = {d + "_1_": {"resize": "xor2_2"} for d in ("d00", "d01", "d10")}
        with self.assertRaises(ValueError):
            replicated(sizes)
        sizes["d11_1_"] = {"resize": "xor2_1"}
        with self.assertRaises(ValueError):
            replicated(sizes)

    def test_archives_add_only_mirrored_arithmetic(self):
        for plan, source, count in (("kh4s", "kh4-1450-250", 100),
                                    ("kh3s", "kh3-1600-320", 104),
                                    ("kj3s1475", "kj3-1475-270-270", 56)):
            with self.subTest(plan=plan):
                base = read(EDA / "balance/pareto/plans" / (source + ".json"))
                sized = read(HERE / (plan + ".json"))
                self.assertEqual(base, dict(sized, edits=sized["edits"][:-count]))
                extra = sized["edits"][-count:]
                groups = replicated({e["instance"]: e for e in extra})
                self.assertEqual(4 * len(groups), count)
                for cell in groups.values():
                    self.assertRegex(cell, "^" + PREFIX + KINDS + "_2$")


if __name__ == "__main__":
    unittest.main()
