"""Verify the short-phase fit and the measured CPU deck records offline."""

import json
from dataclasses import asdict
from hashlib import sha256
from unittest import TestCase

from surfing.burst_clock.dual import HERE, Trial, burst, fixture, preset, short_tail
from surfing.burst_clock.dual.check import cases, loaded, pin
from surfing.burst_clock.dual.tune import update


class DualTest(TestCase):
    def test_steps(self):
        data = json.loads((HERE / "fit.json").read_bytes())
        trim = preset(HERE.parent / "direct_fit.json")
        steps = data["steps"]
        for i, row in enumerate(steps):
            self.assertEqual(json.loads(json.dumps(asdict(trim))), row["trim_ff"])
            deck = fixture(Trial(trim=trim))
            self.assertEqual(sha256(deck.encode()).hexdigest(), row["deck_sha256"])
            if i + 1 < len(steps):
                trim = update(trim, (row["rise_ps"], row["high_ps"], row["select_ps"]))
        self.assertEqual(trim, preset())
        self.assertLessEqual(steps[-1]["max_error_ps"], 0.3)
        self.assertNotIn("Xburst_st0 ", "\n".join(burst()))
        self.assertEqual(short_tail().taps[-4:], (2, 1, 2, 1))

    def test_screen(self):
        record = json.loads((HERE / "results.json").read_bytes())
        self.assertEqual(record["hardware"], loaded(preset()))
        self.assertEqual(record["short_hardware"], loaded(short_tail()))
        self.assertEqual(set(cases(preset())), set(record["cases"]))
        for name, trial in cases(preset()).items():
            row = record["cases"][name]
            self.assertEqual(sha256(fixture(trial).encode()).hexdigest(), row["deck_sha256"])
            self.assertEqual(row["inputs"], json.loads(json.dumps(asdict(trial))))
            self.assertAlmostEqual(
                row["per_burst_pj"], sum(row["energy_pj"].values()) / trial.slots.count("A"), places=5
            )
            self.assertAlmostEqual(
                row["slack_ps"]["rearm"], trial.period - max(row["select_low_ps"]) - record["guard_ps"]
            )
            self.assertEqual(row["passed"], name not in ("cpu5200", "plus5", "minus5"))
            self.assertEqual(
                row["passed"], min(*row["slack_ps"].values(), *row["enable"]["slack_ps"].values()) >= 0
            )

    def test_runt(self):
        tr = Trial("AI", period=5200)
        t = [0, 1000, 1200, 3000, 6000, 6300, 7200]
        v = [0, 0, 1.8, 0, 0, 0, 0]
        pin(t, v, tr, 1)
        for index, value in [(2, 1.4), (5, 0.25), (5, 1.8)]:
            bad = v.copy()
            bad[index] = value
            with self.assertRaises(ValueError):
                pin(t, bad, tr, 1)
