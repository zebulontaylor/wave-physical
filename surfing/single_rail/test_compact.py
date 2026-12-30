"""Check the compact arithmetic and its balanced pulse mapping."""

import json
import os
from pathlib import Path
import random
import tempfile
import unittest

from surfing.single_rail import balance, compact, map as mapper


class CompactTest(unittest.TestCase):
    def test_reject_unknown_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "source.v").write_text(compact.source().replace("assign sum=d;", "assign sum=0;"))
            with self.assertRaisesRegex(ValueError, "unexpected compact source"):
                compact.prove_reference(out)

    @unittest.skipUnless(os.environ.get("SKY130HD"), "set SKY130HD to the test library directory")
    def test_balanced_dot(self):
        liberty = Path(os.environ["SKY130HD"]).resolve() / mapper.TT
        with tempfile.TemporaryDirectory() as tmp:
            base, out = Path(tmp) / "base", Path(tmp) / "balanced"
            original = compact.compile_dot(base, liberty, banks=3, depth=5)
            self.assertEqual([bank["relays"] for bank in original["banks"]], [34, 16, 10])
            self.assertEqual(sum(c["name"].startswith("g") for c in original["cells"]), 238)
            plan = balance.balance(base, out, liberty, 800, allowance=100, first_spread=790)
            self.assertLessEqual(plan["stages"][0]["after"]["spread_ps"], 790)
            edited = json.loads((out / "design.json").read_text())
            for folder in (base, out):
                self.assertIn("dot4compact_wave weighted product identity proved",
                              (folder / "weights.log").read_text())
                for name in ("cec.log", "products.log"):
                    self.assertIn("Networks are equivalent", (folder / name).read_text())
            outputs = {c["pins"]["X"]: c["name"] for c in edited["cells"]
                       if c["type"] == mapper.RELAY}
            rng = random.Random(1)
            words = [0, 0xffffffff, *(rng.getrandbits(32) for _ in range(256))]
            for word in words:
                bits = mapper.evaluate(edited, word)
                self.assertEqual(bits, mapper.evaluate(original, word))
                actual = sum(bits[outputs[net]] << i for i, net in enumerate(edited["outputs"]))
                expected = sum(((word >> i) & 15) * ((word >> (16 + i)) & 15)
                               for i in range(0, 16, 4))
                self.assertEqual(actual, expected)


if __name__ == "__main__":
    unittest.main()
