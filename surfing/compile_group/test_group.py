"""Exercise assignment invariants and old-route diagnostics without an EDA tool."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from surfing.compile import emit
from surfing.compile_io import bench, interface
from surfing.compile_io.test_interface import rows, wires
from surfing.compile_group import _rewire, identity, rebind
from surfing.compile_group.compare import timing
from surfing.compile_group.search import assign, inventory
from surfing.wires.build import connectivity


class PlanTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.g = wires(36)
        cls.d = emit.design(cls.g, rows(cls.g))
        cls.graph = connectivity(cls.d["deck"])
        _, pins = inventory(cls.graph)
        cls.original = {k: cls.graph["branches"][k][0] for k in pins}

    def plan(self, a, b, *, cross=False):
        targets = self.original.copy()
        targets[a], targets[b] = targets[b], targets[a]
        graph = connectivity(_rewire(self.d["deck"], targets))
        return dict(cross_spines=cross, assignment=targets,
                    input_sha256=identity(self.d, self.graph), output_sha256=identity(self.d, graph))

    def test_search_localizes_distant_loads(self):
        groups, pins = inventory(self.graph)
        points = {}
        for i, (n, loads) in enumerate(groups.items()):
            points[f"x{n}:out"] = 50000*i, 0
            for j, a in enumerate(loads):
                points[pins[a]] = 50000*i + 1000*(j+1), 1000
        a, b = pins["f36"], pins["f45"]
        points[a], points[b] = points[b], points[a]
        layout = SimpleNamespace(graph=self.graph, pin=points.__getitem__)
        loads = {n:dict(cap_ff=30) for n in self.graph["nets"]}
        targets = assign(layout, loads, False)
        self.assertEqual(targets["f36"], self.original["f45"])
        self.assertEqual(targets["f45"], self.original["f36"])
        self.assertEqual(targets, assign(layout, loads, False))

    def test_same_tap_and_new_words(self):
        plan = self.plan("f36", "f45")
        new = emit.design(self.g, [(2, emit.evaluate(self.g, 2)[1]), (0, 1)], "ff")
        revised = rebind(new, plan)
        self.assertEqual(revised["source"], new["source"])
        self.assertEqual(revised["physical_kinds"], new["physical_kinds"])
        graph = interface.attach(revised, interface.core(revised))["graph"]
        self.assertEqual(graph["branches"]["f36"], [self.original["f45"], "xg36:fast"])
        self.assertEqual(graph["nets"]["t36"], self.graph["nets"]["t36"])

    def test_never_cross_level(self):
        with self.assertRaisesRegex(ValueError, "changed level"):
            rebind(self.d, self.plan("f0", "f36", cross=True))

    def test_cross_spine_requires_explicit_option(self):
        plan = self.plan("f36", "f54")
        with self.assertRaisesRegex(ValueError, "restricted tap"):
            rebind(self.d, plan)
        revised = rebind(self.d, dict(plan, cross_spines=True))
        self.assertEqual(connectivity(revised["deck"])["branches"]["f36"][0], self.original["f54"])

    def test_spare_slot_and_capacity_limit(self):
        plan = self.plan("f36", "f36")
        plan["assignment"]["f36"] = self.original["f52"]
        graph = connectivity(_rewire(self.d["deck"], plan["assignment"]))
        plan["output_sha256"] = identity(self.d, graph)
        rebind(self.d, plan)
        plan["assignment"]["f36"] = self.original["f45"]
        with self.assertRaisesRegex(ValueError, "invalid load bank"):
            rebind(self.d, plan)

    def test_reject_stale_master_or_plan(self):
        plan = self.plan("f36", "f45")
        wrong = deepcopy(self.d)
        wrong["physical_kinds"]["xg36"] = "sand"
        with self.assertRaisesRegex(ValueError, "different circuit"):
            rebind(wrong, plan)
        plan["assignment"] = self.original
        with self.assertRaisesRegex(ValueError, "changed pulse assignment"):
            rebind(self.d, plan)

    def test_missing_pi_half(self):
        broken = dict(self.d, deck=self.d["deck"].replace("Cwirep0_1_l0p0b", "Cbad"))
        with self.assertRaisesRegex(ValueError, "incomplete pulse"):
            rebind(broken, self.plan("f36", "f45"))

    def test_registered_bench_requires_fresh_route(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)
            (path/"regroup.json").write_text(json.dumps(self.plan("f36", "f45")))
            with self.assertRaisesRegex(ValueError, "no execution record"):
                bench.design(self.g, rows(self.g), route=path)

    def test_old_arrival_comparison_requires_complete_train(self):
        a, b = "p0_1_l0", "p1_1_l0"
        events = dict(x=dict(rise_ps=[40], fall_ps=[60]), y=dict(rise_ps=[50], fall_ps=[70]))
        groups, targets = {a:["x"], b:["y"]}, {"x":b, "y":a}
        self.assertEqual(timing(events, groups, targets, 1, 5)["min_delta_ps"], -10.)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            timing(events, groups, targets, 2, 5)


if __name__ == "__main__":
    unittest.main()
