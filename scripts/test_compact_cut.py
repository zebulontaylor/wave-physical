from copy import deepcopy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from compact_cut import CUTS, insert_cut
from screen import CORNERS, PREFIX, ROOT, synthesize
from test_tile_map import fixture
from tile_map import replicate


def tile_fixture():
    kernel = fixture()
    cells = kernel["cells"]
    # Two extra terms put 12 distinct bits at the cut. Bit 86 fans out
    # to both high gates, while bit 89 stays inside the second stage.
    for i in (10, 11):
        cells[f"_xor{i}"] = deepcopy(cells[f"_xor{i-2}"])
        cells[f"_xor{i}"]["connections"]["X"] = [77+i]
    for bit, name, a, c in ((8, "add7_2", 85, 87), (9, "add8_0", 89, 88)):
        cells[name] = dict(type=PREFIX + "xor3_1", attributes={"hdlname": name + " parity"},
                           connections=dict(A=[a], B=[86], C=[c], X=[81+bit]),
                           port_directions=dict(A="input", B="input", C="input", X="output"))
        cells[f"_out{bit}"]["connections"]["D"] = [81+bit]
    return replicate(kernel)


class CompactCutTest(unittest.TestCase):
    def test_shared_crossings_and_low_result_bits(self):
        tile = tile_fixture()
        self.assertEqual(insert_cut(tile, 48)["width_per_dot"], 12)
        cells = tile["cells"]
        pins = {name: cell["connections"] for name, cell in cells.items()}
        q = {p["D"][0]: p["Q"] for name, p in pins.items() if name.startswith("mid_")}
        self.assertEqual(len(q), 48)
        for dot in ("d00", "d01", "d10", "d11"):
            lo, hi = pins[dot + "add7_2"], pins[dot + "add8_0"]
            self.assertEqual(lo["B"], q[pins[dot + "_xor9"]["X"][0]])
            self.assertEqual(hi["B"], lo["B"])
            self.assertEqual(hi["A"], lo["X"])
            self.assertEqual(pins[dot + "_out9"]["D"], hi["X"])
            self.assertEqual(pins[dot + "_out0"]["D"], q[pins[dot + "_xor0"]["X"][0]])

    def test_invalid_cuts(self):
        for width in (0, 48.0, 49, 64):
            with self.assertRaisesRegex(ValueError, "midpoint"):
                insert_cut(tile_fixture(), width)
        with self.assertRaisesRegex(ValueError, "crossing bits"):
            insert_cut(tile_fixture(), 60)
        tile = tile_fixture()
        tile["cells"]["d00add8_0"]["attributes"].clear()
        with self.assertRaisesRegex(ValueError, "reverse crossing"):
            insert_cut(tile, 48)

    @unittest.skipUnless(os.getenv("SKY130HD"), "requires SKY130HD and Yosys")
    def test_every_cut_preserves_the_mapped_data_graph(self):
        tt = Path(os.environ["SKY130HD"]).resolve() / (PREFIX + CORNERS[0] + ".lib")
        rtl = ROOT.parent / "wave-array" / "rtl" / "dot4compact.sv"
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            synthesize(folder, "dot4compact_wave", rtl, tt)
            kernel = json.loads((folder / "mapped.json").read_text())["modules"]["dot4compact_wave"]
        original = replicate(kernel)
        for width in CUTS:
            with self.subTest(width=width):
                tile = replicate(kernel)
                insert_cut(tile, 4*width)
                cells = tile["cells"]
                added = cells.keys() - original["cells"].keys()
                self.assertEqual(len(added), 4*width)
                bypass = {}
                for name in added:
                    reg = cells.pop(name)
                    self.assertEqual(reg["type"], PREFIX + "dfxtp_1")
                    pins = reg["connections"]
                    self.assertEqual(pins["CLK"], tile["ports"]["clk"]["bits"])
                    bypass[pins["Q"][0]] = pins["D"]
                for cell in cells.values():
                    for pin, (bit,) in cell["connections"].items():
                        if bit in bypass:
                            cell["connections"][pin] = bypass[bit]
                self.assertEqual(cells, original["cells"])
