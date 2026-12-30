"""Check both carry polarities and the grouped carry across two adders."""

from copy import deepcopy
import json
import os
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest

from surfing.single_rail import lean_pad, map as mapper, rewrite


def chain():
    """Two alternating compressors share their intervening carry."""
    cells = [
        dict(name="g1", type="xor2_1", pins=dict(A="a", B="b", X="p")),
        dict(name="g2", type="xor2_1", pins=dict(A="p", B="cin", X="s0")),
        dict(name="g3", type="a22oi_1", pins=dict(A1="a", A2="b", B1="cin", B2="p", Y="c")),
        dict(name="g4", type="xnor2_1", pins=dict(A="d", B="e", Y="q")),
        dict(name="g5", type="xor2_1", pins=dict(A="q", B="c", X="s1")),
        dict(name="g6", type="o22ai_1", pins=dict(A1="d", A2="e", B1="q", B2="c", Y="cout")),
    ]
    for net in ("s0", "s1", "cout"):
        cells.append(dict(name=net, type=mapper.RELAY, pins=dict(D=net, X="out_" + net)))
    for cell in cells:
        cell["stage"] = 0
    return dict(inputs=["a", "b", "cin", "d", "e"], phases=[], banks=[dict(depth=4, relays=3)],
                cells=cells, depth_limit=4)


class RewriteTest(unittest.TestCase):
    def check_all(self, design, edits):
        original = deepcopy(design)
        modified = rewrite.apply(design, edits)
        self.assertEqual(design, original)
        for word in range(1 << len(design["inputs"])):
            self.assertEqual(mapper.evaluate(modified, word), mapper.evaluate(original, word))
        return modified

    def test_options(self):
        design = chain()
        for carry, options in rewrite.choices(design).items():
            for option in options:
                with self.subTest(carry=carry, option=option):
                    self.check_all(design, {carry: option})

    def test_grouped_carry(self):
        for first in ("shared", "split", "flip", "dual"):
            with self.subTest(first=first):
                design = self.check_all(chain(), {"g3": first, "g6": "lookahead"})
                circuit = rewrite.Circuit(design)
                self.assertEqual(circuit.cells["g6"]["type"], "nand2_1")
                self.assertEqual(circuit.loads["c"], {"g5"})
                self.assertNotIn("lookahead", rewrite.choices(design).get("g3", ()))
                self.assertNotIn("split", rewrite.choices(design).get("g6", ()))

    def test_product_polarity(self):
        design = chain()
        design["inputs"] = list("uvwxyzde")
        for i, net in enumerate(("a", "b", "cin")):
            a, b = design["inputs"][2 * i:2 * i + 2]
            design["cells"].insert(i, dict(name=f"g{7+i}", type="and2_1", stage=0,
                                           pins=dict(A=a, B=b, X=net)))
        modified = self.check_all(design, {"g3": "majority_neg"})
        self.assertEqual(rewrite.Circuit(modified).cells["g3"]["type"], "maj3_1")
        design["cells"].append(dict(name="tap", type=mapper.RELAY, stage=0, pins=dict(D="a", X="tap_a")))
        with self.assertRaisesRegex(ValueError, "majority_neg"):
            rewrite.apply(design, {"g3": "majority_neg"})

    def test_reject_padded_graph(self):
        design = chain()
        design["cells"].insert(0, dict(name="gdelay", type="clkdlybuf4s25_1", stage=0,
                                       pins=dict(A="cin", X="padded")))
        design["cells"][3]["pins"]["B1"] = "padded"
        with self.assertRaisesRegex(ValueError, "branch delays"):
            rewrite.apply(design, {"g3": "split"})

    @unittest.skipUnless(os.environ.get("SKY130HD"), "set SKY130HD to the test library directory")
    def test_p24(self):
        liberty = Path(os.environ["SKY130HD"]) / mapper.TT
        archive = Path(__file__).with_name("evidence") / "carry5.tar.xz"
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "base"
            out = Path(tmp) / "edited"
            source.mkdir()
            with tarfile.open(archive) as tar:
                for filename in ("design.json", "balance.json", "mapped.v", "source.v", "small.lib"):
                    (source / filename).write_bytes(tar.extractfile(filename).read())
            edits = dict(g153="split", g125="split", g171="split_swap",
                         g237="flip", g239="prop", g262="lookahead")
            report = rewrite.build(source, out, liberty, edits)
            self.assertIn("Networks are equivalent", (out / "cec.log").read_text())
            self.assertEqual(report["rewrite"], edits)
            self.assertNotIn("generate", report)
            old, new = (json.loads((folder / "design.json").read_text()) for folder in (source, out))
            self.assertEqual(lean_pad.unpad(old), lean_pad.unpad(new))
            self.assertEqual([b["relays"] for b in new["banks"]], [15, 10])


if __name__ == "__main__":
    unittest.main()
