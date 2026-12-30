"""Audit launch pairing, timing and the held-out pre-route burst without running SPICE."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from surfing.compile import emit
from surfing.compile.check import launch_timing
from surfing.compile_tx2 import banks

HERE = Path(__file__).resolve().parent
EDA = HERE.parents[2]/"wave-eda"


def bus(counts):
    """Capture each physical pair so swapped and dropped clones stay visible."""
    bits = [i for i, count in enumerate(counts) for _ in range(count)]
    k = len(bits)
    nodes = [dict(id=k+i, op="sbuf", level=1, args=[i], invert=[bool(i%2)]) for i in range(k)]
    return dict(name="clones", depth=1, inputs=list(range(k)), input_bits=bits,
                launch=[f"d{i}" for i in range(len(counts))], nodes=nodes,
                outputs=list(range(k, 2*k)), output_invert=[bool(i%2) for i in range(k)],
                capture=[f"q{i}" for i in range(k)])


class Wiring(unittest.TestCase):
    def test_mixed_drives(self):
        g = bus([1, 2, 3, 4])
        groups, tx = banks(g)
        self.assertEqual(groups, [[0], [1, 2], [3, 4], [5], [6, 7], [8, 9]])
        self.assertEqual(tx, [0, 1, 2, 2, 3, 3])
        rows = [(x, emit.evaluate(g, x)[1]) for x in range(16)]
        d = emit.layout(emit.design(g, rows, corner="ss", high_ps=1200, offset_ps=110))
        self.assertEqual(d["source"]["words"], list(range(16)))
        self.assertEqual(d["data_offset_ps"], 110)
        self.assertEqual(d["source"]["high_ps"], 1200)
        text = d["deck"]
        self.assertEqual(re.findall(r"^Vd(\d+) ", text, re.M), list("0123"))
        self.assertEqual(launch_timing(d), {i: f"f{ids[0]}" for ids in groups for i in ids})
        for j, (ids, bit) in enumerate(zip(groups, tx, strict=True)):
            op = "surf_tx2" if len(ids) == 2 else "surf_tx"
            outputs = " ".join(f"t{i} n{i}" for i in ids)
            self.assertIn(f"Xtx{j} d{bit} f{ids[0]} {outputs} vdd {op}\n", text)
        for i in range(20):
            for pin in emit.rail(i):
                self.assertEqual(text.count(f"v({pin})"), 1)
                self.assertIn(f"Cwire{pin} {pin} 0 {1 if i < 10 else 3}f\n", text)
        self.assertNotIn("v(f9)", text)
        self.assertNotIn("Cpad", text)
        with self.assertRaises(ValueError):
            emit.design(g, [(16, 0), (0, 0)])

    def test_gate_and_launch_capacity(self):
        # One spine accepts 32 transmitters or 64 logic cells in each bank.
        for width in (31, 32, 33, 64, 65):
            g = bus([2]*width)
            d = emit.layout(emit.design(g, [(0, 0), (1, 3)]))
            self.assertEqual(len(d["pins"]["spines"]), (width+31)//32)
            self.assertEqual(Counter(d["physical_kinds"].values())["surf_tx2"], width)
            self.assertEqual(len(launch_timing(d)), 2*width)

    def test_bad_clones(self):
        for counts in ([1, 5], [1, 0, 2], [0, 1], [2, 0]):
            with self.assertRaises(ValueError):
                banks(bus(counts))
        g = bus([1, 2])
        with self.assertRaises(ValueError):
            banks(dict(g, input_bits=[0, 1, 0]))


class Evidence(unittest.TestCase):
    @unittest.skipUnless(shutil.which("yosys"), "Yosys needed to regenerate mapped RTL")
    def test_heldout(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            subprocess.run([sys.executable, "-B", "-m", "surfing.lower", "frontend/dot4.json",
                            "../wave-array/rtl/dot4.sv", "--mapper", "auto", "--scheduler", "auto",
                            "--duplicate", "--capture-lead", "2", "--out", tmp], cwd=EDA, check=True,
                           stdout=subprocess.PIPE)
            subprocess.run([sys.executable, "-B", "-m", "surfing.lower.examples", "--out", tmp],
                           cwd=EDA, check=True)
            graph = json.loads((out/"dot4_wave.json").read_text())
            rows = []
            for suffix in ("", "_holdout"):
                r = json.loads((HERE/f"evidence/tt720{suffix}.json").read_text())
                vectors = emit.vectors(out/f"dot4_wave{suffix}.hex")
                d = emit.layout(emit.design(graph, vectors))
                meta = emit.metadata(d)
                for key in ("graph_sha256", "deck_sha256", "groups", "tx_bits", "expected", "source"):
                    self.assertEqual(meta[key], r[key])
                for filename, text in d["cell_files"].items():
                    self.assertEqual(sha256(text.encode()).hexdigest(), r["includes_sha256"][filename])
                self.assertEqual(Counter(d["physical_kinds"].values()), r["cells"])
                self.assertEqual(r["coverage"]["driver_events"], len(vectors)*306)
                self.assertEqual(r["coverage"]["q_bits"], len(vectors)*10)
                self.assertEqual(r["q"]["fixed"], bool(suffix))
                self.assertEqual(r["verdict"], "pass")
                self.assertFalse(r["errors"])
                self.assertGreaterEqual(min(r["q"]["margin_ps"]), 20)
                self.assertTrue(all(item["old_arithmetic_high"] > 0 for item in r["overlap"]))
                self.assertEqual(len(r["overlap"]), len(vectors)-1)
                for quality in r["quality"].values():
                    self.assertEqual(quality["incomplete_groups"], 0)
                    self.assertGreaterEqual(quality["min_peak"]["volts"], .9*r["supply_v"])
                    self.assertLessEqual(quality["max_reset"]["volts"], .1*r["supply_v"])
                rows.append(r)
            training, holdout = rows
            self.assertTrue(set(training["source"]["words"]).isdisjoint(holdout["source"]["words"]))
            self.assertEqual(training["read_ps"], holdout["read_ps"])
            self.assertEqual(training["includes_sha256"], holdout["includes_sha256"])


if __name__ == "__main__":
    unittest.main()
