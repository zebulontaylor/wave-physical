"""Replay the measured output pins on a reduced-width, explicitly decoded interface."""

import unittest

from surfing.compile_io import check
from surfing.readout import registered, replay


def smaller_bank(n=3):
    row = registered.verify("registered-dot")
    # Treat the first three measured outputs as a generic registered circuit.
    results = [
        registered.connected.run.graph.reference("dot4", w) & ((1 << n) - 1)
        for w in row["source"]["words"]
    ]
    d = dict(
        name="generic",
        source=row["source"],
        expected=results,
        useful=6,
        cycles=3,
        corner="tt",
        high_ps=303,
        read_delay_ps=800,
        graph={"outputs": list(range(n))},
        pins={},
        annotation={"ideal": False},
        capture_q=[f"out{i}" for i in range(n)],
        capture_clocks=[f"pin_xout{i}_clk" for i in range(n)],
    )
    return check.receiver(d), registered.read(replay.HERE / "registered-dot-pins.json")


class Bank(unittest.TestCase):
    def test_explicit_truth_and_latency(self):
        for width in (1, 3, 7):
            d, events = smaller_bank(width)
            result = check.capture(d, events)
            self.assertTrue(result["passed"])
            self.assertEqual(result["rail_pulses"], width * 9)
            self.assertEqual([v["word"] for v in result["capture"][3:]], d["expected"][:6])
            self.assertEqual(result["read_ps"], 2720)
            self.assertEqual(result["margin_ps"]["hold"], 6.626)

    def test_reversed_pair_rejected(self):
        d, events = smaller_bank()
        d["pins"]["outputs"][1].reverse()
        with self.assertRaisesRegex(ValueError, "wrong output"):
            check.capture(d, events)

    def test_missing_output_events(self):
        d, events = smaller_bank()
        d["expected"].pop()
        with self.assertRaisesRegex(ValueError, "wrong expected"):
            check.capture(d, events)
        d["capture_clocks"].pop()
        with self.assertRaisesRegex(ValueError, "incomplete"):
            check.receiver(d)

    def test_bad_drain_or_missing_hold(self):
        d, events = smaller_bank()
        with self.assertRaisesRegex(ValueError, "drain"):
            check.capture(dict(d, cycles=4), events)
        d["expected"][-1] ^= 1
        with self.assertRaisesRegex(ValueError, "repeat"):
            check.capture(d, events)


class Launch(unittest.TestCase):
    def test_arbitrary_input_width_and_polarity(self):
        src = dict(rise_ps=200, stop_ps=3200, period_ps=720, words=[0, 5, 1, 1])
        d = dict(source=src, input_width=3, groups=[[0], [1], [2]], roots=["spine"])
        times = list(range(0, 3201, 5))
        roots = replay.roots(d)

        def clock(start, width):
            return [1.8 * int(any(r + start <= t < r + start + width for r in roots)) for t in times]

        for inv in (True, False):
            volts = dict(spine=clock(200, 360))
            for i in range(d["input_width"]):
                data = [
                    (src["words"][min(len(roots) - 1, max(0, (t - 200) // 720))] >> i) & 1 for t in times
                ]
                volts[f"pin_xl{i}_gate_n"] = clock(100, 360)
                volts[f"pin_xl{i}_d"] = volts[f"lat{i}"] = [1.8 * (v ^ inv) for v in data]
                volts[f"pin_xtx{i}_d"] = volts[f"d{i}"] = [1.8 * v for v in data]
                volts[f"f{i}"] = clock(300, 300)
            timing, _ = registered.arrival(dict(d, invert_inputs=inv), times, volts)
            self.assertGreater(timing["ext_pre"][0], 90)
            with self.assertRaisesRegex(ValueError, "incorrect input"):
                registered.arrival(dict(d, invert_inputs=not inv), times, volts)
            with self.assertRaisesRegex(ValueError, "mapping"):
                registered.arrival(dict(d, invert_inputs=inv, tx_bits=[0, 1, 1]), times, volts)
