"""Check the packed tile proof and its rejection of wiring and evidence changes."""

from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.single_rail import tile_map, tile_verify


class TileVerifyTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.variant = Path(tmp.name) / "tile"
        self.out = Path(tmp.name) / "proof"
        self.design = tile_map.compile_tile(self.variant)

    def test_wrong_row_or_column(self):
        for port in ("rows", "cols"):
            with self.subTest(port=port):
                design, _ = tile_verify.load(self.variant)
                design["cells"][0]["pins"]["A" if port == "rows" else "B"] = port + "16"
                with self.assertRaisesRegex(ValueError, "wrong input cone for sum 0"):
                    tile_verify.check_wiring(design)

    def test_wrong_bit_within_sum(self):
        # Swapping two bits of one sum leaves the union of its input cones intact.
        relays = {c["pins"]["X"]: c["pins"] for c in self.design["cells"]
                  if c["type"] == "pulse_relay"}
        relays["sums0"]["X"], relays["sums1"]["X"] = "sums1", "sums0"
        outputs = tile_verify.check_wiring(self.design)
        with self.assertRaisesRegex(ValueError, "expected"):
            tile_verify.check_words(self.design, outputs)

    def test_changed_netlist(self):
        mapped = self.variant / "mapped.v"
        mapped.write_text(mapped.read_text().replace(".A(rows0)", ".A(rows1)", 1))
        with self.assertRaisesRegex(ValueError, "mapped.v differs"):
            tile_verify.load(self.variant)

    def test_wrong_bank_counts(self):
        # A stale cut can preserve the total number of relays.
        self.design["banks"][0]["relays"] -= 1
        self.design["banks"][1]["relays"] += 1
        with self.assertRaisesRegex(ValueError, "relay counts differ"):
            tile_verify.check_wiring(self.design)

    @unittest.skipUnless(shutil.which("yosys") and shutil.which("yosys-abc"),
                         "requires Yosys and ABC")
    def test_split_carry_tile(self):
        variant = self.variant.with_name("carry")
        design = tile_map.compile_tile(variant, tile_map.ARCHIVE.with_name("carry5.tar.xz"))
        with patch.object(tile_verify, "RANDOM_WORDS", 16):
            summary = tile_verify.verify(variant, self.out)
            self.assertEqual(summary["sha256"]["mapped.v"], design["sha256"]["mapped.v"])
            self.assertIn("select -assert-count 100 dot4_sr/t:pulse_relay",
                          (self.out / "proof.ys").read_text())

    @unittest.skipUnless(shutil.which("yosys") and shutil.which("yosys-abc"),
                         "requires Yosys and ABC")
    def test_proof_and_validation(self):
        with patch.object(tile_verify, "RANDOM_WORDS", 16):
            summary = tile_verify.verify(self.variant, self.out)
            self.assertEqual(summary["words"], {"directed": 133, "random": 16, "seed": 15})
            self.assertEqual(summary["sha256"]["mapped.v"], self.design["sha256"]["mapped.v"])
            tile_verify.validate(self.out, summary, self.design)
            (self.out / "collapsed.v").write_text("assign X = !D;\n")
            with self.assertRaisesRegex(ValueError, "proof hash mismatch"):
                tile_verify.validate(self.out, summary, self.design)


if __name__ == "__main__":
    unittest.main()
