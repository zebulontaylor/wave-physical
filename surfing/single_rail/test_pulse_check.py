"""Inject clock, data, pulse and reset errors into sampled dot4 bursts."""

import unittest

from surfing.single_rail.pulse_check import audit


def fixture(words=(0, 0, 0x10001, 0x10001, 0)):
    launches = [600 * (i + 1) for i in range(len(words))]
    time = list(range(0, launches[-1] + 901, 5))
    stage = dict(root="phase0", eval_root="eval0", open_ps=0, close_ps=300,
                 eval_open_ps=100, eval_close_ps=200, min_leaf_ps=280, min_eval_ps=90,
                 x_late_ps=70, reset_late_ps=60, pulses=[])
    meta = dict(period_ps=600, launches_ps=launches, guard_ps=20, supply_v=1,
                stop_ps=time[-1], area_um2=10, step_ps=5, stages=[stage], words=words)
    volts = {"i(vdd)": [-.001] * len(time)}
    for pin, start, width in (("phase0", 0, 300), ("eval0", 100, 100),
                              ("fast", 25, 300), ("e", 40 + 100, 100)):
        volts[pin] = [int(any(t0 + start <= t < t0 + start + width for t0 in launches))
                      for t in time]
        if pin in ("phase0", "eval0"):
            for t0 in launches:
                volts[pin][(t0+start)//5] = volts[pin][(t0+start+width)//5] = .5
    for i in range(10):
        d, x, output = f"d{i}", f"x{i}", f"sum{i}"
        bits = [int(bool(word) and i == 0) for word in words]
        stage["pulses"].append(dict(d=d, fast="fast", e="e", x=x, output=output, values=bits))
        volts[d] = [bits[max(0, min(len(words)-1, t//600 - 1))] for t in time]
        volts[x] = [int(any(bit and t0 + 175 <= t < t0 + 350
                            for bit, t0 in zip(bits, launches, strict=True))) for t in time]
        volts[output] = volts[x].copy()
    return meta, time, volts


class TestPulseCheck(unittest.TestCase):
    def test_transfer(self):
        train = audit(*fixture())
        self.assertEqual(train["verdict"], "pass", train["diagnostics"])
        self.assertAlmostEqual(train["occupied_mw"], 1)
        self.assertEqual(train["observed_words"], [0, 0, 1, 1, 0])
        holdout = audit(*fixture((0x10001, 0, 0, 0x10001, 0x10001)), read_ps=train["read_ps"])
        self.assertEqual(holdout["verdict"], "pass")
        self.assertTrue(holdout["fixed_read"])
        self.assertGreaterEqual(holdout["min_margin_ps"], 20)
        self.assertIn("read", audit(*fixture(), read_ps=340)["errors"])

    def test_clock_faults(self):
        for pin, start, end, value, error in (
                ("phase0", 600, 900, 0, "fast"), ("e", 985, 1000, 1, "e"),
                ("fast", 625, 650, 0, "fast"), ("eval0", 705, 735, 0, "e")):
            meta, time, volts = fixture()
            volts[pin][start//5:end//5] = [value] * ((end-start)//5)
            self.assertIn(error, audit(meta, time, volts)["errors"])

    def test_during_evaluate(self):
        for stamp in (1920, 2000, 2050):
            meta, time, volts = fixture()
            volts["d0"][stamp//5] = 0
            self.assertIn("d", audit(meta, time, volts)["errors"])

    def test_pulse_faults(self):
        for pin, start, end, value, error in (
                ("x0", 1975, 2150, 0, "pulse"), ("x0", 1975, 2010, 0, "x"),
                ("x0", 2100, 2105, .88, "pulse"), ("x0", 710, 715, .12, "pulse"),
                ("x0", 1800, 1975, 1, "pulse"), ("x0", 2150, 2575, 1, "reset"),
                ("sum0", 1975, 2150, 0, "output")):
            meta, time, volts = fixture()
            volts[pin][start//5:end//5] = [value] * ((end-start)//5)
            result = audit(meta, time, volts, read_ps=250)
            self.assertIn(error, result["errors"], (pin, start, result))

    def test_zero_only(self):
        result = audit(*fixture((0, 0, 0)))
        self.assertEqual(result["verdict"], "pass")
        self.assertLess(result["read_ps"], 325)
        self.assertIn("read", audit(*fixture((0, 0, 0)), read_ps=410)["errors"])
