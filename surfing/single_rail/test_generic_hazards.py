"""Check pulse timing and activity on small mapped gate networks."""

from copy import deepcopy
import unittest

from surfing.single_rail import generic_hazards as hazards
from surfing.single_rail import generic_vectors, map as mapper


def relay(name, stage, data, output):
    return dict(name=name, stage=stage, type=mapper.RELAY,
                pins=dict(D=data, X=output, E=f"e{stage}", FAST=f"f{stage}"))


def design(inputs, cells, stages):
    return dict(inputs=inputs, cells=cells, banks=[{} for _ in range(stages)],
                phases=[f"f{i}" for i in range(stages)],
                evaluates=[f"e{i}" for i in range(stages)])


class HazardsTest(unittest.TestCase):
    def test_wide_probes_and_input_bounds(self):
        words = hazards.probes(137)
        self.assertEqual(words, hazards.probes(137))
        self.assertTrue(all(0 <= word < 1 << 137 for word in words))
        for width in (2, 3, 4, 5, 6, 7, 137):
            bursts = generic_vectors.word_bursts(width)
            probes = hazards.probes(width)
            self.assertTrue(set(probes).isdisjoint(bursts["holdout"]))
            self.assertEqual(probes[:8], tuple(bursts["training"]))
            if width >= 5:
                self.assertEqual(probes[8:], tuple(bursts["fresh"]))
        circuit = design(["a"], [relay("r", 0, "a", "q")], 1)
        for invalid in ([], [2], [-1], [1.0]):
            with self.assertRaises(ValueError):
                hazards.estimate(circuit, arcs={}, launches={}, clocks={"r": (0, 0)}, words=invalid)

    def test_repeated_words_return_to_zero(self):
        # The first bank has one rising and one falling input transition.
        # The second bank sees two separate pulses for the two consecutive ones.
        cells = [relay("r0", 0, "a", "x"),
                 dict(name="g", stage=1, type="inv_2", pins=dict(A="x", Y="y")),
                 relay("r1", 1, "y", "q")]
        circuit = design(["a"], cells, 2)
        original = deepcopy(circuit)
        arcs = {("g", "A", 1, 0): (15, 20), ("g", "A", 0, 1): (25, 10)}
        first, second = hazards.estimate(circuit, arcs=arcs, launches={"x": (80, 10, 60, 10)},
                                         clocks={"r0": (4, 20), "r1": (8, 22)}, words=[1, 1, 0])
        self.assertEqual(circuit, original)
        self.assertAlmostEqual(first["setup_ps"], 11.7 - 4)
        self.assertAlmostEqual(first["hold_ps"], 20 + 11.7)
        self.assertEqual(first["rises"], {"r0": 2})
        self.assertEqual(second["rises"], {"g": 2, "r1": 1})
        self.assertEqual(second["falls"], second["rises"])
        self.assertEqual(second["setup_ps"], 80 + 15 + 13 - 8)
        self.assertEqual(second["hold_ps"], 22 - (60 + 25 - 6.5))
        self.assertEqual(second["clear_ps"], 60 + 25 + 6.5 - 8)
        self.assertEqual(second["spread_ps"], second["setup_ps"] + second["hold_ps"])

    def test_reconvergent_pulse_and_inertial_cancellation(self):
        # A and B reach the same XOR from one input. The XOR's settled
        # result is always zero, but a delayed B can expose a high pulse.
        circuit = design(["a"], [
            dict(name="d", stage=0, type="dlygate4sd3_1", pins=dict(A="a", X="b")),
            dict(name="g", stage=0, type="xor2_1", pins=dict(A="a", B="b", X="y")),
            relay("r", 0, "y", "q")], 1)
        arcs = {("g", pin, src, dst): (20, 10)
                for pin in ("A", "B") for src in (0, 1) for dst in (0, 1)}
        for delay in (0, 10, 40):
            for bit in (0, 1):
                arcs["d", "A", bit, bit] = (delay, 10)
            bank, = hazards.estimate(circuit, arcs=arcs, launches={}, clocks={"r": (0, 0)}, words=[0, 1])
            self.assertEqual(bank["rises"]["r"], 0)
            self.assertEqual(bank["glitches"], 4 if delay == 40 else 0)
            self.assertEqual(bank["transitions"], 2 + bank["glitches"])
            if delay == 40:
                self.assertEqual(bank["setup_ps"], 66.5)
                self.assertEqual(bank["hold_ps"], -13.5)
            else:
                self.assertEqual(bank["spread_ps"], 0)

    def test_tied_opposing_inputs_use_only_sensitized_arcs(self):
        circuit = design(["a", "b", "c", "d"], [
            dict(name="g", stage=0, type="a22oi_1",
                 pins=dict(A1="a", A2="b", B1="c", B2="d", Y="y")),
            relay("r", 0, "y", "q")], 1)
        # A2 is low, so A1 cannot affect Y. Only B1 drives the output.
        arcs = {("g", "B1", 1, 0): (40, 10), ("g", "B1", 0, 1): (50, 10)}
        bank, = hazards.estimate(circuit, arcs=arcs, launches={}, clocks={"r": (0, 0)}, words=[12, 9])
        self.assertEqual(bank["setup_ps"], 56.5)
        self.assertEqual(bank["hold_ps"], -33.5)
        self.assertEqual(bank["glitches"], 0)

    def test_control_buffers_are_excluded(self):
        circuit = design(["a"], [
            dict(name="tree", type=mapper.BUFFER, stage=0, pins=dict(A="e0", X="leaf")),
            dict(name="branch", type=mapper.BUFFER, stage=0, pins=dict(A="leaf", X="leaf2")),
            relay("r", 0, "a", "q")], 1)
        circuit["cells"][-1]["pins"]["E"] = "leaf2"
        bank, = hazards.estimate(circuit, arcs={}, launches={"a": (80, 10, 50, 20)},
                                 clocks={"r": (5, 10)}, words=[0, 1])
        self.assertEqual(bank["rises"], {"r": 1})
        self.assertEqual(bank["falls"], {"r": 1})
        self.assertEqual(bank["setup_ps"], 80 + 6.5 - 5)
        self.assertEqual(bank["hold_ps"], 10 - (50 - 13))


if __name__ == "__main__":
    unittest.main()
