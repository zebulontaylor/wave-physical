"""Exercise packed references and independent bursts without a PDK or simulator."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from surfing.single_rail import generic_vectors as vectors


def mapping(width):
    """Reverse the bus and replace the last output bit with an XOR across banks."""
    inputs = [f"i{i}" for i in range(width)]
    outputs = [f"o{i}" for i in range(width)]
    cells = [
        dict(name="first", type="pulse_relay", stage=0,
             pins=dict(D=inputs[0], X="cross", E="eval0", FAST="phase0")),
        dict(name="last", type="pulse_relay", stage=0,
             pins=dict(D=inputs[-1], X="other", E="eval0", FAST="phase0")),
        dict(name="combine", type="xor2_2", stage=1, pins=dict(A="cross", B="other", X="mixed")),
        dict(name="result", type="pulse_relay", stage=1,
             pins=dict(D="mixed", X=outputs[-1], E="eval1", FAST="phase1")),
    ]
    # The order of the output relays differs from the scalar port order.
    for i in range(1, width):
        cells.append(dict(name=f"pass{i}", type="pulse_relay", stage=1,
                          pins=dict(D=inputs[i], X=outputs[-1 - i], E="eval1", FAST="phase1")))
    return dict(inputs=inputs, outputs=outputs, phases=["phase0", "phase1"],
                evaluates=["eval0", "eval1"], cells=cells)


class GenericVectorsTest(unittest.TestCase):
    def test_independent_streams(self):
        for width in (1, 2, 3, 4, 5, 6, 7, 16, 32, 65, 257):
            with self.subTest(width=width):
                bursts = vectors.word_bursts(width)
                self.assertEqual(bursts, vectors.word_bursts(width))
                self.assertEqual(list(bursts), ["training", "fresh", "holdout"])
                for words in bursts.values():
                    self.assertEqual(len(words), 8)
                    self.assertTrue(all(0 <= word < 1 << width for word in words))
                training, fresh, holdout = bursts.values()
                self.assertEqual(training[0] ^ training[1], (1 << width) - 1)
                if width > 1:
                    self.assertTrue(set(training).isdisjoint(fresh + holdout))
                if width >= 5:
                    self.assertEqual(len(set(training + fresh + holdout)), 24)

    def test_packed_inputs_and_outputs(self):
        width = 70
        design = mapping(width)
        words = [0, 1, 1 << 69, (1 << 69) + 1, 1 << 64, (1 << 70) - 1]
        expected = [0, 1 << 69, (1 << 69) + 1, 1, 1 << 5, (1 << 69) - 1]
        bits = vectors.expected(design, iter(words))
        self.assertEqual([row["first"] for row in bits], [0, 1, 0, 1, 0, 1])
        self.assertEqual([row["last"] for row in bits], [0, 0, 1, 1, 0, 1])
        self.assertEqual(vectors.pack(design, bits), expected)
        self.assertEqual(vectors.results(design, words), expected)
        for rows in vectors.bursts(design).values():
            for word, result in rows:
                reversed_word = int(f"{word:070b}"[::-1], 2)
                self.assertEqual(result, reversed_word ^ ((word >> 69) << 69))

    def test_external_comparison_preserves_order_and_repeats(self):
        design = mapping(70)
        rows = [(1 << 69, (1 << 69) + 1), (1, 1 << 69), (1, 1 << 69)]
        self.assertEqual(vectors.verify(design, iter(rows)), rows)
        with TemporaryDirectory() as temp:
            path = Path(temp) / "vectors.hex"
            path.write_text("".join(f"{word:x} {result:X}\n" for word, result in rows))
            self.assertEqual(vectors.load(design, path), rows)
            path.write_text("1 0\n")
            with self.assertRaisesRegex(ValueError, "reference mismatch at launch 0"):
                vectors.load(design, path)
            path.write_text("-1 0\n")
            with self.assertRaisesRegex(ValueError, "expected two unsigned hex words"):
                vectors.load(design, path)

    def test_reject_invalid_widths_and_references(self):
        design = mapping(5)
        for width in (0, -1, False, 1.5):
            with self.assertRaises(ValueError):
                vectors.word_bursts(width)
        for word in (-1, 32, True, 1.5):
            with self.assertRaisesRegex(ValueError, "input word does not fit at launch 1"):
                vectors.results(design, [0, word])
        for result in (-1, 32, False, 0.0):
            with self.assertRaisesRegex(ValueError, "reference mismatch at launch 1"):
                vectors.verify(design, [(0, 0), (0, result)])
        with self.assertRaises(ValueError):
            vectors.verify(design, [])


if __name__ == "__main__":
    unittest.main()
