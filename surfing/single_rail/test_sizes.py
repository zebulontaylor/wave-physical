"""Check data drive choices, relay reset values and the proof library."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.reference import hd
from surfing.single_rail import balance, compact, lean_taper, map as mapper, sizes, spice


class SizesTest(unittest.TestCase):
    def test_gate_outputs(self):
        for base, choices in sizes.SIZES.items():
            inputs = ["A", "B"]
            if base == "inv_1":
                inputs = ["A"]
            elif base == "maj3_1":
                inputs = ["A", "B", "C"]
            elif base in ("a22oi_1", "o22ai_1"):
                inputs = ["A1", "A2", "B1", "B2"]
            output = mapper.output_pin(base)
            gate = dict(name="g", type=base, pins={**dict(zip(inputs, inputs)), output: "d"})
            design = dict(inputs=inputs, phases=[], cells=[gate])
            words = range(1 << len(inputs))
            expected = [mapper.evaluate(design, word, nets=True)["d"] for word in words]
            for kind in choices:
                with self.subTest(kind=kind):
                    gate["type"] = kind
                    self.assertEqual(mapper.output_pin(kind), output)
                    self.assertEqual([mapper.evaluate(design, word, nets=True)["d"]
                                      for word in words], expected)

    def test_reset_recomputes_downstream_logic(self):
        design = dict(inputs=["a"], phases=[], cells=[
            dict(name="r0", type=mapper.RELAY, pins=dict(D="a", X="x")),
            dict(name="g", type="inv_2", pins=dict(A="x", Y="y")),
            dict(name="r1", type=mapper.RELAY, pins=dict(D="y", X="out")),
        ])
        self.assertEqual(mapper.evaluate(design, 1), dict(r0=1, r1=0))
        self.assertEqual(mapper.evaluate(design, 1, nets=True, reset=True),
                         dict(a=1, x=0, y=1, out=0))

    def test_read_sized_gate(self):
        module = dict(ports=dict(a=dict(bits=[1]), b=dict(bits=[2]), sum=dict(bits=[3])),
                      cells=dict(g=dict(type=mapper.PREFIX + "xor2_4",
                                        connections=dict(A=[1], B=[2], X=[3]))))
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "logic.json").write_text(json.dumps(dict(modules=dict(dot=module))))
            _, gates, _, _ = mapper.read_graph(out)
            self.assertEqual(gates[3], ("xor2_4", dict(A=1, B=2)))

    def test_model_coverage_and_stale_cache(self):
        geometry = json.loads((hd.HERE.parent / "area/hd.json").read_text())["cells"]
        self.assertLessEqual(sizes.BASE.keys(), geometry.keys() | spice.CARRY_GEOMETRY.keys())
        self.assertLessEqual(sizes.BASE.keys(), spice.EXTRA.keys())
        with TemporaryDirectory() as tmp, patch.object(hd, "CACHE", Path(tmp)), \
                patch.object(hd, "fetch", return_value=[]):
            (hd.CACHE / (hd.PREFIX + "a22oi_2.spice")).write_text("stale")
            with self.assertRaisesRegex(ValueError, "unexpected cached model"):
                spice.stage_models(hd.CACHE, "tt", {"a22oi_2"})

    @unittest.skipUnless(os.getenv("SKY130HD"), "set SKY130HD to the OpenROAD test library directory")
    def test_resized_dot(self):
        liberty = Path(os.environ["SKY130HD"]).resolve() / mapper.TT
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            graph, gates, inputs, outputs = compact.synthesize(out, liberty)
            self.assertFalse(set(sizes.BASE) & {kind for kind, _ in gates.values()})
            lean_taper.replace_gates(graph, gates, inputs)
            design = mapper.assemble(graph, gates, inputs, outputs, 2, 9, pulse=True)
            areas = sizes.write_library(out, liberty)
            self.assertLessEqual(sizes.BASE.keys(), areas.keys())
            for i, cell in enumerate(design["cells"]):
                if cell["type"] in sizes.SIZES:
                    cell["type"] = sizes.SIZES[cell["type"]][i % 2]
            mapper.emit(out, design)
            mapper.prove(out, design)
            for stage in range(2):
                bounds = balance.bounds(balance.graph(design, stage, out / "small.lib", 1.8))
                self.assertGreater(bounds["late_ps"], bounds["early_ps"])
