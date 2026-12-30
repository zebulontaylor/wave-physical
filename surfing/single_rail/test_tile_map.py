"""Check shared operand wiring, pulse distribution and 10-bit tile results."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import random
from tempfile import TemporaryDirectory
import unittest

from surfing.single_rail import map as mapper, tile_map


class TileMapTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dot = tile_map.lean_dot()
        cls.tile = tile_map.assemble(cls.dot)

    def test_shared_ports_and_local_trees(self):
        cells = self.tile["cells"]
        self.assertEqual(len(cells), 4 * len(self.dot["cells"]))
        self.assertEqual(len({cell["name"] for cell in cells}), len(cells))
        self.assertEqual([bank["relays"] for bank in self.tile["banks"]], [64, 40])
        inputs = self.tile["inputs"]
        self.assertEqual(len(set(inputs)), 64)
        for net in inputs:
            consumers = [cell for cell in cells if net in cell["pins"].values()]
            self.assertEqual(len(consumers), 8)
            self.assertEqual(len({cell["name"].split("_")[0] for cell in consumers}), 2)

        drivers = {cell["pins"]["X"]: cell["pins"]["A"] for cell in cells
                   if cell["type"] == mapper.BUFFER}
        relays = [cell for cell in cells if cell["type"] == mapper.RELAY]
        self.assertEqual(Counter(cell["stage"] for cell in relays), {0: 64, 1: 40})
        for pin, group in (("FAST", "phases"), ("E", "evaluates")):
            for stage, port in enumerate(self.tile[group]):
                leaves = Counter(cell["pins"][pin] for cell in relays if cell["stage"] == stage)
                self.assertEqual(len(leaves), 8)
                self.assertEqual(set(leaves.values()), {8 if stage == 0 else 5})
                roots = {drivers[leaf] for leaf in leaves}
                self.assertEqual(len(roots), 4)
                self.assertEqual({drivers[root] for root in roots}, {port})

    def test_matrix_products_and_internal_bits(self):
        outputs = [cell for cell in self.tile["cells"]
                   if cell["type"] == mapper.RELAY and cell["stage"] == 1]
        self.assertEqual([cell["pins"]["X"] for cell in outputs], [f"sums{i}" for i in range(40)])
        rng = random.Random(1)
        words = [0, (1 << 64) - 1, 0x123456789abcdef0, *(rng.getrandbits(64) for _ in range(64))]
        for word in words:
            bits = mapper.evaluate(self.tile, word)
            actual = sum(bits[cell["name"]] << i for i, cell in enumerate(outputs))
            expected = 0
            for index in range(4):
                row, col = divmod(index, 2)
                a = (word >> (16 * row)) & 0xffff
                b = (word >> (32 + 16 * col)) & 0xffff
                total = sum(((a >> i) & 15) * ((b >> i) & 15) for i in range(0, 16, 4))
                expected |= total << (10 * index)
                for name, bit in mapper.evaluate(self.dot, a | (b << 16)).items():
                    self.assertEqual(bits[f"d{index}_{name}"], bit)
            self.assertEqual(actual, expected)

    def test_emitted_mapping(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            tile_map.compile_tile(out)
            design = json.loads((out / "design.json").read_text())
            mapped = (out / "mapped.v").read_bytes()
            self.assertEqual(design["sha256"]["mapped.v"], sha256(mapped).hexdigest())
            self.assertEqual(mapped.decode(), tile_map.netlist(design))
            with self.assertRaises(FileExistsError):
                tile_map.compile_tile(out)


if __name__ == "__main__":
    unittest.main()
