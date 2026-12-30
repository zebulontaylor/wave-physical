"""Check the split carry edits against the archived cut and arithmetic."""

from collections import Counter
from copy import deepcopy
import json
import os
from pathlib import Path
import random
import tarfile
from tempfile import TemporaryDirectory
import unittest

from surfing.single_rail import balance, lean_leaf, map as mapper, rapid, retime


class RapidTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.source = Path(folder.name) / "split"
        with tarfile.open(Path(__file__).with_name("evidence") / "carry5.tar.xz") as archive:
            archive.extractall(self.source, filter="data")
        self.base = json.loads((self.source / "design.json").read_text())
        self.report = json.loads((self.source / "balance.json").read_text())
        self.design = deepcopy(self.base)

    def test_relay_values_and_edits(self):
        edits = rapid.revise(self.design, self.report)
        balance.insert(self.design, edits)
        cells = {c["name"]: c for c in self.design["cells"]}
        self.assertEqual([b["relays"] for b in self.design["banks"]], [15, 10])
        self.assertEqual({c["name"] for c in cells.values() if c["type"] == "maj3_1"},
                         {"g61", "g67", "g117", "g137", "g143"})
        self.assertEqual(cells["g206"]["pins"]["A"], "n276")
        self.assertEqual(cells["g103"]["pins"]["A"], "n93")
        self.assertNotEqual(cells["g105"]["pins"]["A1"], "n93")
        self.assertEqual(cells["l1_39"]["pins"]["D"], "n39")
        self.assertEqual(len(edits), 14)
        self.assertEqual(balance.delay_area(dict(edits=edits)), self.report["delay_area_um2"])
        rng = random.Random(37)
        for word in [0, 0xffffffff, 0xfff14ff2, 0x4ff2fff1, *(rng.getrandbits(32) for _ in range(128))]:
            self.assertEqual(mapper.evaluate(self.design, word), mapper.evaluate(self.base, word))

    def test_clock_fanout(self):
        rapid.branches(self.design)
        _, (first, output) = lean_leaf._groups(self.design)
        for bank, counts in ((first, [1, 4, 5, 5]), (output, [2, 4, 4])):
            actual = Counter(c["pins"]["E"] for c in bank.values())
            self.assertEqual(sorted(actual.values()), counts)
        self.assertEqual(Counter(c["pins"]["FAST"] for c in first.values()),
                         {"root0": 7, "leaf0_1": 8})
        self.assertEqual({c["pins"]["FAST"] for c in output.values()}, {"root1"})
        self.assertEqual(first[236]["pins"]["E"], "elast0")
        self.assertEqual({n for n, c in output.items() if c["pins"]["E"] == "elast1"}, {42, 43})
        first[236]["name"] = "l0_999"
        with self.assertRaisesRegex(ValueError, "split carry cut"):
            rapid.branches(self.design)

    def test_grouped_carry(self):
        edits = rapid.revise(self.design, self.report, lookahead=True)
        balance.insert(self.design, edits)
        cells = {c["name"]: c for c in self.design["cells"]}
        self.assertEqual(cells["g219"]["type"], "maj3_1")
        self.assertEqual(cells["g262"]["type"], "nand2_1")
        self.assertNotEqual(cells["g250"]["pins"]["B"], "n219")
        self.assertEqual(len(edits), 15)
        rng = random.Random(219)
        for _ in range(128):
            word = rng.getrandbits(32)
            self.assertEqual(mapper.evaluate(self.design, word), mapper.evaluate(self.base, word))

    def test_short_carry(self):
        with self.assertRaisesRegex(ValueError, "one carry"):
            rapid.revise(self.design, self.report, lookahead=True, short_carry=True)
        edits = rapid.revise(self.design, self.report, short_carry=True)
        balance.insert(self.design, edits)
        cells = {c["name"]: c for c in self.design["cells"]}
        self.assertEqual(cells["g61"]["type"], "maj3_2")
        self.assertEqual(cells["g262"]["type"], "o22ai_1")
        self.assertNotEqual(cells["g173"]["pins"]["B"], "n198")
        self.assertEqual(len(edits), 16)
        rng = random.Random(61)
        for _ in range(128):
            word = rng.getrandbits(32)
            self.assertEqual(mapper.evaluate(self.design, word), mapper.evaluate(self.base, word))

    @unittest.skipUnless(os.environ.get("SKY130HD"), "set SKY130HD to the TT library directory")
    def test_proof(self):
        liberty = Path(os.environ["SKY130HD"]) / mapper.TT
        for name in ("rapid", "look", "short"):
            with self.subTest(name=name):
                out = self.source.parent / name
                report = rapid.build(self.source, out, liberty, lookahead=name == "look",
                                     short_carry=name == "short")
                self.assertEqual(report["mapped_sha256"], retime.digest(out / "mapped.v"))
                self.assertEqual(report["source_sha256"], retime.digest(self.source / "mapped.v"))
                self.assertIn("Networks are equivalent", (out / "cec.log").read_text())
                with self.assertRaises(FileExistsError):
                    rapid.build(self.source, out, liberty)


if __name__ == "__main__":
    unittest.main()
