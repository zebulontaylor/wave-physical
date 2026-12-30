"""Structural, pin, aperture and reproducibility checks without analog simulation."""

from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from surfing.compile import emit
from surfing.compile_span import deck, plan, windows

HERE = Path(__file__).resolve().parent
EDA = HERE.parents[2]/"wave-eda"


def node(i, level, op, *args):
    return dict(id=i, level=level, op=op, args=list(args), invert=[False]*len(args))


def toy(op="sxor"):
    return dict(name="two", launch=["a", "b"], capture=["y"], inputs=[0, 1], depth=2,
                nodes=[node(2, 1, "sbuf", 0), node(3, 1, "sbuf", 1), node(4, 2, op, 2, 3)],
                outputs=[4], output_invert=[False])


class Contract(unittest.TestCase):
    def test_swap_each_rail_once(self):
        for flip in (True, False):
            g = toy()
            g["nodes"][0]["invert"] = [True]
            g["nodes"][2]["invert"][0] = flip
            g["output_invert"] = [True]
            before = deepcopy(g)
            proof = plan.certificate(g)
            self.assertEqual(proof["removed"], [2])
            result = plan.verify(g, proof)
            self.assertEqual(g, before)
            for word in range(4):
                self.assertEqual(emit.evaluate(g, word)[1], emit.evaluate(result, word)[1])
            with self.assertRaisesRegex(ValueError, "non-unit"):
                emit.levels(result)

    def test_witness_and_source_digests(self):
        g = toy()
        proof = plan.certificate(g)
        for change in (dict(removed=[3]), dict(removed=[2, 2]), dict(removed=[True]),
                       dict(removed=[0]), dict(removed=[4]), dict(removed=[2, 3])):
            with self.assertRaises(ValueError):
                plan.verify(g, dict(proof, **change))
        g["output_invert"][0] = True
        with self.assertRaisesRegex(ValueError, "different source"):
            plan.verify(g, proof)

    def test_one_anchor_on_each_conducting_branch(self):
        g = toy("sand")
        self.assertEqual(plan.select(g), [])
        with self.assertRaisesRegex(ValueError, "fire"):
            plan.contract(g, [2])
        g.update(inputs=[0, 1, 2], launch=["a", "b", "c"], outputs=[6],
                 nodes=[node(3+i, 1, "sbuf", i) for i in range(3)] + [node(6, 2, "smaj", 3, 4, 5)])
        self.assertEqual(plan.select(g), [3])
        with self.assertRaisesRegex(ValueError, "fire"):
            plan.contract(g, [3, 4])
        g["nodes"][-1]["op"] = "sxor3"
        self.assertEqual(plan.select(g), [3, 4])

    def test_shared_relay_and_early_receiver(self):
        g = toy()
        g.update(nodes=[node(2, 1, "sbuf", 0), node(3, 1, "sxor", 0, 1),
                        node(4, 2, "sxor", 2, 3), node(5, 2, "sxor", 2, 3)],
                 outputs=[4, 5], output_invert=[False]*2, capture=["y", "z"])
        self.assertEqual(plan.select(g), [])
        with self.assertRaisesRegex(ValueError, "loads"):
            plan.contract(g, [2])
        g.update(nodes=toy()["nodes"], outputs=[2, 4], capture_lead=1)
        self.assertEqual(plan.select(g), [3])
        with self.assertRaisesRegex(ValueError, "internal"):
            plan.contract(g, [2])

    def test_pin_distances_and_dual_transmitter(self):
        g = dict(toy(), launch=["a"], input_bits=[0, 0])
        d = deck.design(g, [(0, 0), (1, 0)], plan.certificate(g), shift=20)
        self.assertIn("Xtx0 pin_xtx0_d f0 t0 n0 t1 n1 vdd surf_tx2", d["deck"])
        self.assertIn("Rpin_xg3_at t0 pin_xg3_at 17.858", d["deck"])
        self.assertIn("Rpin_xg3_bt t2 pin_xg3_bt 8.929", d["deck"])
        self.assertIn("Xb0_0 inject b0_neg1", d["deck"])
        self.assertIn("Xb0_neg0 clk ", d["deck"])

    def test_two_short_resets_cannot_be_joined(self):
        signals = [[0, 0, 0, 1, 0, 0, 0, 0], [0, 0, 0, 0, 0, 0, 0, 1]]
        self.assertEqual(windows.low_span(list(range(8)), signals, .1, 0, 7), (4, 6))

    def test_disjoint_words_fail_even_when_each_window_is_open(self):
        spans = {("active", 2): (10, 60)}
        windows.intersect(spans, ("spacer", 2), 180, 220, 100)
        windows.intersect(spans, ("spacer", 2), 430, 480, 300)
        self.assertEqual(windows.limits(spans)["spacer"]["width_ps"], -10)

    def test_match_surviving_gate_after_renumbering(self):
        base = {("spacer", 2): (10, 20), ("spacer", 3): (10, 110)}
        skip = {("spacer", 2): (10, 100)}
        self.assertEqual(windows.retention(base, skip, [2], 90)["below_required"], 0)
        self.assertEqual(windows.retention(base, skip, [2], 91)["below_required"], 1)


@unittest.skipUnless(shutil.which("yosys"), "requires Yosys")
class Evidence(unittest.TestCase):
    def replay(self, stem, mapper, sources):
        evidence = json.loads((HERE/"evidence"/f"{stem}.json").read_text())
        with tempfile.TemporaryDirectory() as out:
            cmd = [sys.executable, "-B", "-m", "surfing.lower", sources/f"{stem}.json",
                   sources/f"{stem}.sv", "--mapper", mapper, "--scheduler", "auto",
                   "--optimize", "--score", "area", "--duplicate", "--capture-lead", "2",
                   "--out", out]
            subprocess.run(cmd, check=True, cwd=EDA, stdout=subprocess.PIPE)
            file = f"{stem}_wave.json"
            g = json.loads((Path(out)/file).read_text())
            report = json.loads((Path(out)/"reports"/file).read_text())
        plan.bind_source(g, report)
        with self.assertRaises(ValueError):
            plan.bind_source(g, dict(report, proof="failed"))
        self.assertEqual(plan.certificate(g), evidence["certificate"])
        if stem == "adc4":
            sparse = plan.verify(g, evidence["certificate"])
            for word in range(512):
                total = (word & 15) + ((word >> 4) & 15) + (word >> 8)
                self.assertEqual(emit.evaluate(g, word)[1], total)
                self.assertEqual(emit.evaluate(sparse, word)[1], total)
            for key, file in (("0", "train.hex"), ("hold", "hold.hex")):
                rows = emit.vectors(sources/file)
                self.assertEqual([word for word, _ in rows], evidence["inputs"][key])
                for word, expected in rows:
                    self.assertEqual(emit.evaluate(sparse, word)[1], expected)
        self.assertEqual(evidence["status"], "fail")
        retained = evidence["spacer_retained"]
        self.assertEqual(retained["required_percent"], 90)
        self.assertLess(retained["min_percent"], retained["required_percent"])
        self.assertGreater(retained["below_required"], 0)
        for name, words in evidence["inputs"].items():
            for shift in ([0, -20, 20] if name == "0" and "motion" in evidence["base"] else [0]):
                key = str(shift) if shift else name
                for label, omitted in (("base", []), ("skip", None)):
                    proof = plan.certificate(g, omitted)
                    bits = 4 if stem == "adc4" else 8
                    mask = (1 << bits)-1
                    rows = [(w, (w & mask)+((w >> bits) & mask)+(w >> (2*bits))) for w in words]
                    d = deck.design(g, rows, proof, shift=shift)
                    saved = evidence[label]["runs"][key]
                    self.assertEqual(emit.metadata(d)["deck_sha256"], saved["deck_sha256"])
                    self.assertEqual(saved["verdict"], "pass")
                    self.assertFalse(saved["errors"])
                    self.assertTrue(any(a+20 <= evidence["read_ps"] <= b-20
                                        for a, b in saved["common_q_bands_ps"]))

    def test_adc4(self):
        self.replay("adc4", "auto", HERE/"example")

    def test_add8(self):
        self.replay("add8", "increment", EDA/"surfing/lower")


if __name__ == "__main__":
    unittest.main()
