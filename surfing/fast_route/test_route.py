"""Check a mixed circuit with unclocked levels before detailed routing."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from surfing import fast_route
from surfing.compile import fast
from surfing.compile.fast_select import select
from surfing.compile_route.place import read
from surfing.compile_route.route import placement_report
from surfing.wires import build


class TimingSinks(unittest.TestCase):
    def test_static_layers_between_tx2_and_timed_receiver_driver(self):
        graph = dict(name="shared", inputs=[0, 1], input_bits=[0, 0], launch=["a"],
                     depth=3, outputs=[4], output_invert=[False], nodes=[
                         dict(id=2, op="sand", level=1, args=[0, 1], invert=[False, False]),
                         dict(id=3, op="sbuf", level=2, args=[2], invert=[False]),
                         dict(id=4, op="sbuf", level=3, args=[3], invert=[False])])
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            lower, vectors = root/"shared.json", root/"shared.hex"
            lower.write_text(json.dumps(graph))
            vectors.write_text("0 0\n1 1\n")
            selection = select(graph, "off")
            path = root/"mixed"
            d, layout = fast_route.run(path, lower, vectors, selection=selection, inputs_only=True)
            self.assertEqual(d["pins"]["leaves"], [["f0"], [], [], ["f4"]])
            self.assertEqual(layout.graph["counts"]["surf_tx2"], 1)
            self.assertEqual(layout.graph["counts"]["inv_240"], 2)
            for i, kind in ((2, "sand_static"), (3, "sbuf_static")):
                instance = f"xg{i}"
                self.assertEqual(layout.kind(instance), kind)
                self.assertNotIn("fast", layout.graph["cells"][instance][1])
                self.assertNotIn(f"f{i}", layout.graph["branches"])
                self.assertNotIn(f"p0_{i-1}_l0", layout.graph["nets"])
                self.assertEqual(build.macro_text((path/"cells.lef").read_text(), kind),
                                 build.macro_text(fast.LEF.read_text(), kind))
            saved = read(path)
            fast.check_route(saved.graph, d)
            report = placement_report(saved)
            self.assertEqual(report["occupied_um2"]["logic"],
                             round(sum(report["widths"][k] for k in saved.graph["logic_kinds"])*build.SITE, 4))
            fast_route.check(path, lower, vectors, selection=selection)
            with self.assertRaisesRegex(ValueError, "regenerated"):
                fast_route.check(path, lower, vectors, selection=select(graph, "weak"))

            routed = root/"spread"
            options = dict(selection=selection, spread=True, guides=True, drt_iterations=32)
            fast_route.run(routed, lower, vectors, inputs_only=True, **options)
            self.assertTrue((routed/"spread.json").is_file())
            script = (routed/"route.tcl").read_text()
            self.assertIn("source guides.tcl", script)
            self.assertIn("-droute_end_iter 32", script)
            fast_route.check(routed, lower, vectors, **options)
            with self.assertRaisesRegex(ValueError, "regenerated"):
                fast_route.check(routed, lower, vectors, **{**options, "guides": False})
