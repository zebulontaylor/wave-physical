"""Test the lowering-to-placement boundary without starting OpenROAD."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from surfing.compile import emit
from surfing.grouping.group import Placement
from surfing.grouping.place import Rows, clear_gaps
from surfing.pack_rows.place import DX
from surfing.wires import build
from surfing.compile_route.place import Seed, landing, polish, read
from surfing.compile_route.planner import Recipe, evaluate, legal, select
from surfing.compile_route.route import connected, prepare


def parity():
    return dict(name="odd", inputs=[0, 1, 2], outputs=[3], output_invert=[True], depth=1,
                nodes=[dict(id=3, op="sxor3", args=[0, 1, 2], level=1, invert=[True, False, False])])


class CompilerPlacement(unittest.TestCase):
    def test_swapped_pair(self):
        d = emit.design(parity(), [(0, 0), (1, 1)])
        graph = build.connectivity(d["deck"])
        connected(d, graph)
        inputs = graph["cells"]["xg3"][1]
        inputs["at"], inputs["af"] = inputs["af"], inputs["at"]
        with self.assertRaisesRegex(ValueError, "rail polarity"):
            connected(d, graph)

    def test_wrong_pulse_tap(self):
        d = emit.design(parity(), [(0, 0), (1, 1)])
        graph = build.connectivity(d["deck"])
        graph["cells"]["xp0_1_b0"][1]["in"] = "b0_0"
        with self.assertRaisesRegex(ValueError, "tap"):
            connected(d, graph)

    def test_nearest_legal_slot(self):
        for gap in range(20):
            for target in range(-1, 21):
                legal = [x for x in range(gap-4+1) if x != 1 and gap-x-4 != 1]
                got = landing(0, gap, 4, target)
                if not legal:
                    self.assertIsNone(got)
                else:
                    self.assertIn(got, legal)
                    self.assertEqual(abs(got-target), min(abs(x-target) for x in legal))

    def test_one_site_between_fixed_chains(self):
        p = Placement.__new__(Placement)
        p.rows = [("0", "0", "N", "13", "460"), ("0", "5440", "FS", "13", "460")]
        p.lef = {"inv": (4*DX, 5440, {})}
        p.graph = {"cells": {k: ["inv", {}] for k in ("a", "b", "c")}}
        p.instances = {"a": (0,0,"N"), "b": (4*DX,0,"FN"), "c": (9*DX,0,"N")}
        p.fixed = {"a", "c"}
        polish(p, clear_gaps)
        Rows(p)
        self.assertEqual(p.instances["a"], (0,0,"N"))
        self.assertEqual(p.instances["b"], (4*DX,5440,"S"))
        self.assertEqual(p.instances["c"], (9*DX,0,"N"))

    def test_folded_three_input_master(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            lower, vectors = root/"odd.json", root/"odd.hex"
            lower.write_text(json.dumps(parity()))
            vectors.write_text("0 0\n1 1\n7 1\n")
            out = root/"build"
            d, layout = prepare(out, lower, vectors)
            result = json.loads((out/"preflight.json").read_text())
            self.assertEqual(layout.kind("xg3"), "sxor3")
            self.assertEqual(result["counts"]["surf_tx"], 3)
            self.assertEqual(result["nets"]["data"], 8)
            self.assertEqual(layout.graph["physical_kinds"], d["physical_kinds"])
            self.assertEqual(layout.tcl(), (out/"placement.tcl").read_text())
            self.assertEqual(0, result["met2_edge_conflicts"])
            self.assertEqual(read(out).instances, layout.instances)
            (out/"placement.tcl").write_text("unexpected Tcl command")
            with self.assertRaisesRegex(ValueError, "placement.tcl"):
                read(out)

    def test_arbitrary_instance_labels(self):
        d = emit.design(parity(), [(0, 0), (1, 1)])
        graph = build.connectivity(d["deck"])
        graph.update(core_um=56, physical_kinds=d["physical_kinds"])
        names = {k: f"u{i}" for i,k in enumerate(graph["cells"])}

        def rename(pin):
            name, sep, suffix = pin.partition(":")
            return names.get(name, name)+sep+suffix

        for key in ("cells", "physical_kinds"):
            graph[key] = {names[k]: value for k,value in graph[key].items()}
        graph["nets"] = {net: {rename(p): role for p, role in terms.items()}
                         for net, terms in graph["nets"].items()}
        graph["branches"] = {k: [src, rename(pin)] for k,(src,pin) in graph["branches"].items()}
        root = Path(__file__).resolve().parents[1]
        lef = (root/"autocell/narrow.lef").read_text() + (root/"cell_shrink/folded.lef").read_text()
        layout = Seed(d, graph, lef)
        legal(layout)
        self.assertTrue(layout.fixed)
        self.assertTrue(all(k.startswith("u") for k in layout.instances))
        self.assertGreater(evaluate(layout)["cost"], 0.)
        with self.assertRaisesRegex(ValueError, "finite"):
            evaluate(layout, scorer=lambda _: dict(cost=float("inf")))
        bad = deepcopy(layout)
        k = min(layout.fixed)
        bad.instances[k] = 0, 0, "N"
        with self.assertRaisesRegex(ValueError, "anchor"):
            legal(bad, layout)

        def change_circuit(proposal, **kwargs):
            proposal.graph["ports"].clear()

        with self.assertRaisesRegex(ValueError, "changed graph"):
            select(layout, Recipe(), optimizer=change_circuit)
        self.assertTrue(layout.graph["ports"])
