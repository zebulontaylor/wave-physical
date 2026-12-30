"""Test the timing-directed challenge without a physical build."""

from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from surfing.single_rail import generic_probe, generic_vectors


def example():
    """Two source relays feed an XOR with different launch times."""
    inputs = [f"i{i}" for i in range(6)]
    cells = [
        dict(name="a", stage=0, type="pulse_relay", pins=dict(D="i0", X="x", E="e0", FAST="f0")),
        dict(name="b", stage=0, type="pulse_relay", pins=dict(D="i1", X="z", E="e0", FAST="f0")),
        dict(name="g", stage=1, type="xor2_1", pins=dict(A="x", B="z", X="y")),
        dict(name="r", stage=1, type="pulse_relay", pins=dict(D="y", X="q", E="e1", FAST="f1")),
    ]
    design = dict(inputs=inputs, outputs=["q"], cells=cells, banks=[{}, {}],
                  evaluates=["e0", "e1"], phases=["f0", "f1"])
    arcs = {("g", pin, src, dst): (20, 10)
            for pin in ("A", "B") for src in (0, 1) for dst in (0, 1)}
    launches = dict.fromkeys(inputs, (30, 10, 10, 10))
    launches.update(x=(40, 10, 50, 10), z=(100, 10, 90, 10))
    timing = SimpleNamespace(arcs=arcs, launches=launches, pulses={},
                             clocks={"a": (5, 15), "b": (5, 15), "r": (10, 20)})
    return design, timing


class ProbeTest(unittest.TestCase):
    def test_candidate_pool(self):
        for width in (5, 6, 10, 11, 137):
            words = generic_probe.pool(width)
            self.assertEqual(words, generic_probe.pool(width))
            self.assertTrue(all(0 <= word < 1 << width for word in words))
            reserved = set().union(*generic_vectors.word_bursts(width).values())
            self.assertTrue(reserved.isdisjoint(words))
            pairs = list(zip(words[::2], words[1::2], strict=True))
            available = (1 << width) - len(reserved)
            if width >= 6:
                self.assertLessEqual(len(set(words)), available - 8)
                available -= 8
            self.assertEqual(len(pairs), min(512, available * (available - 1)))
            self.assertEqual(len(set(pairs)), len(pairs))
            self.assertTrue(all(a != b for a, b in pairs))
        with self.assertRaisesRegex(ValueError, "eight words"):
            generic_probe.pool(4)

    def test_directed_edges_and_later_bank_glitches(self):
        design, timing = example()
        banks = generic_probe._gates(design, timing)
        rising = generic_probe._profile(design["inputs"], banks, timing.launches, 0, 3)
        falling = generic_probe._profile(design["inputs"], banks, timing.launches, 3, 0)
        self.assertEqual(rising.bounds[:2], [31.5, -8.5])
        self.assertEqual(falling.bounds[:2], [11.5, 11.5])
        # The second bank sees the same pair of independent pulses in
        # either order. Both evaluation and reset expose a glitch at Y.
        self.assertEqual(rising.bounds[2:], [116.5, -43.5, 106.5])
        self.assertEqual(rising.bounds[2:], falling.bounds[2:])
        self.assertEqual(rising.glitches, [set(), {"y"}])

    def test_greedy_selection_covers_complementary_extremes(self):
        profile = generic_probe._Profile
        baseline = [profile([10, 10, 10, 10, 10], [set(), set()])]
        candidates = {
            (1, 2): profile([20, 10, 10, 10, 10], [set(), set()]),
            (3, 4): profile([10, 20, 10, 10, 10], [set(), set()]),
            (5, 6): profile([10, 10, 20, 20, 20], [set(), set()]),
            (7, 8): profile([10, 10, 10, 10, 10], [{"a"}, {"b"}]),
            (9, 10): profile([10, 10, 10, 10, 10], [set(), set()]),
        }
        result = generic_probe._select(baseline, candidates)
        self.assertEqual(result, [5, 6, 7, 8, 1, 2, 3, 4])

    def test_challenge_is_deterministic_and_disjoint(self):
        design, timing = example()
        original = deepcopy(design)
        rc = {"a": {"cap_ff": 1.0}}
        with patch.object(generic_probe.generic_cost, "_Timing", return_value=timing) as model:
            words = generic_probe.challenge(design, liberty="tt", rc=rc)
            model.assert_called_once_with(design, "tt", rc)
            self.assertEqual(words, generic_probe.challenge(design, liberty="tt", rc=rc))
        self.assertEqual(design, original)
        self.assertEqual(len(words), 8)
        self.assertEqual(len(set(words)), 8)
        pool = generic_probe.pool(len(design["inputs"]))
        pairs = set(zip(pool[::2], pool[1::2], strict=True))
        self.assertTrue(all(pair in pairs for pair in zip(words[::2], words[1::2], strict=True)))


if __name__ == "__main__":
    unittest.main()
