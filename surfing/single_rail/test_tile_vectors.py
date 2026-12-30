"""Check the tile reference against directed cases and the single-dot streams."""

from pathlib import Path
import unittest

from surfing.single_rail.tile_vectors import pack, stimuli, sums, tile


class TileVectorsTest(unittest.TestCase):
    def test_packing(self):
        word = pack(0x4321, 0x8765, 0xcba9, 0xfedc)
        self.assertEqual(word, 0xfedccba987654321)
        self.assertEqual(sums(word), [110, 140, 278, 356])
        self.assertEqual(tile(word), 110 | 140 << 10 | 278 << 20 | 356 << 30)
        for invalid in (-1, 1 << 16):
            with self.assertRaises(ValueError):
                pack(0, 0, 0, invalid)
        for invalid in (-1, 1 << 64):
            with self.assertRaises(ValueError):
                tile(invalid)

    def test_lane_and_output_selection(self):
        # A single nonzero pair must affect only its row and column.
        for row in range(2):
            for col in range(2):
                for lane in range(4):
                    operands = [0] * 4
                    operands[row] = 15 << (4 * lane)
                    operands[2 + col] = 9 << (4 * lane)
                    word = pack(*operands)
                    self.assertEqual(tile(word), 135 << (10 * (2 * row + col)))

    def test_bursts(self):
        bursts = stimuli()
        self.assertEqual({name: len(rows) for name, rows in bursts.items()},
                         dict(training=8, fresh=12, challenge=6, holdout=6))
        self.assertEqual(len({word for rows in bursts.values() for word, _ in rows}), 31)
        challenge = bursts["challenge"]
        self.assertEqual(challenge[:2], [(0, [0] * 4), ((1 << 64) - 1, [900] * 4)])
        self.assertEqual(challenge[-1], challenge[-2])
        self.assertEqual(challenge[2][1], [123, 600, 0, 0])
        for name in ("training", "fresh"):
            rows = bursts[name]
            self.assertEqual([values[::3] for _, values in rows[1:3]],
                             [[512, 511], [511, 512]] if name == "training"
                             else [[511, 512], [512, 511]])
            rising = falling = 0
            for (a, _), (b, _) in zip(rows, rows[1:]):
                rising |= ~tile(a) & tile(b)
                falling |= tile(a) & ~tile(b)
            self.assertEqual(rising, (1 << 40) - 1)
            self.assertEqual(falling, (1 << 40) - 1)

    def test_first_dot_matches_single_rail(self):
        root = Path(__file__).resolve().parents[1] / "compile_dot"
        bursts = stimuli()
        for name, path in (("training", "fast/carry.hex"), ("fresh", "fast/fresh.hex"),
                           ("challenge", "dot4_wave.hex"), ("holdout", "dot4_wave_holdout.hex")):
            expected = [tuple(int(x, 16) for x in line.split())
                        for line in (root / path).read_text().splitlines()]
            first = [((word & 0xffff) | (word >> 16 & 0xffff0000), values[0])
                     for word, values in bursts[name]]
            self.assertEqual(first, expected)


if __name__ == "__main__":
    unittest.main()
