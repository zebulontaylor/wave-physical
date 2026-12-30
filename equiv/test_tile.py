"""Check the arithmetic RTL comparison on an existing unedited dot-product map."""

import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from equiv.check import TT
from equiv.tile import prove_tile

KERNEL = ROOT / "build/trials/csa1/dot4csa_wave"


@unittest.skipUnless(os.getenv("SKY130HD") and (KERNEL / "mapped.v").is_file(),
                     "requires SKY130HD and the csa1 trial")
class TileTest(unittest.TestCase):
    def test_rtl_catches_a_wrong_operand_or_clock(self):
        lib = Path(os.environ["SKY130HD"]) / TT
        proof = prove_tile(KERNEL, lib, KERNEL.name)
        self.assertEqual((proof["registers"], proof["output_bits"]), (42, 10))
        original = (KERNEL / "mapped.v").read_text()
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for pin, replacement, error in [
                    (".D(a[0])", ".D(a[1])", "RTL proof failed"),
                    (".CLK(clk)", ".CLK(a[1])", "driven directly by clk")]:
                self.assertIn(pin, original)
                (folder / "mapped.v").write_text(original.replace(pin, replacement, 1))
                with self.subTest(pin=pin), self.assertRaisesRegex(ValueError, error):
                    prove_tile(folder, lib, KERNEL.name)
