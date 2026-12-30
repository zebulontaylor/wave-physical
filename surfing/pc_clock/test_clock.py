"""Verify the measured strobe settings, generated decks and archive offline."""

import json
from hashlib import sha256
from unittest import TestCase

from surfing.burst_clock.check import hardware
from surfing.pc_clock import ORDER, WINDOWS, preset, seed, source, update
from surfing.pc_clock.bench import HERE, fixture
from surfing.pc_clock.check import CORNERS, GUARD, pulses
from surfing.reference import hd


class TimerTest(TestCase):
    def test_finite_line(self):
        lines = source()
        self.assertEqual(len({line.split()[0] for line in lines}), len(lines))
        self.assertEqual(len([line for line in lines if line.endswith(" clkdlybuf4s25_1")]), 82)
        self.assertFalse(any("pulse(" in line.lower() or "pwl(" in line.lower() for line in lines))
        for k in WINDOWS:
            self.assertTrue(any(line.endswith(f" {k} and2_1") for line in lines))
        for invalid in ([], [1, -1], [float("nan")]):
            with self.assertRaises(ValueError):
                source([invalid, *preset()[1:]])

    def test_archive(self):
        data = json.loads((HERE / "results.json").read_text())
        self.assertEqual(data["guard_ps"], GUARD)
        self.assertEqual(set(data["cases"]), set(CORNERS))
        self.assertEqual(data["fit_sha256"], hd.digest(HERE / "fit.json"))
        for corner, (period, step) in CORNERS.items():
            row = data["cases"][corner]
            deck, _ = fixture(corner, preset(), row["caps"], period, 2, step)
            self.assertEqual(row["deck_sha256"], sha256(deck.encode()).hexdigest())
            self.assertEqual(row["hardware"], hardware(source()))
            self.assertGreater(row["tail_low_ps"], GUARD)
            for i, metrics in enumerate(row["slots"]):
                self.assertEqual(
                    metrics["sequence_passed"],
                    min(
                        *metrics["gap_ps"].values(),
                        metrics["return_write_overlap_ps"],
                        metrics["commit_row_overlap_ps"],
                        metrics["next_pc_guard_ps"] + GUARD,
                    )
                    >= GUARD,
                )
                residual = max(
                    abs(row["pins"][name][("rise_ps", "fall_ps")[edge]][i] - goal * period / 40000)
                    for goal, name, edge in ORDER
                )
                self.assertEqual(round(residual, 3), metrics["max_scaled_error_ps"])
        self.assertTrue(data["cases"]["tt"]["sequence_passed"])

    def test_fit(self):
        caps = json.loads((HERE / "results.json").read_text())["cases"]["tt"]["caps"]
        history = json.loads((HERE / "fit.json").read_text())["steps"]
        trim = seed()
        for i, row in enumerate(history):
            self.assertEqual(trim, row["trim_ff"])
            deck, _ = fixture("tt", trim, caps)
            self.assertEqual(row["deck_sha256"], sha256(deck.encode()).hexdigest())
            self.assertEqual(
                row["max_error_ps"],
                round(max(abs(t - v) for (t, _, _), v in zip(ORDER, row["edge_ps"], strict=True)), 3),
            )
            if i + 1 < len(history):
                trim = update(trim, row["edge_ps"])
        self.assertEqual(trim, preset())
        self.assertTrue(all((4 * ff).is_integer() for seg in trim for ff in seg))
        ports = json.loads((HERE / "windows.json").read_text())
        self.assertEqual(
            [ports[k][("rise_ps", "fall_ps")[j]] for _, k, j in ORDER], history[-1]["edge_ps"]
        )

    def test_pulses(self):
        t = [0, 1000, 1100, 1200, 1800, 2100, 2200, 2600]
        signal = [0, 0, 1.8, 0, 0, 0, 0, 0]
        pulses(t, signal, 1.8, 3000, 1)
        for i, v in [(2, 1.5), (5, 0.25), (5, 1.8)]:
            changed = signal.copy()
            changed[i] = v
            with self.assertRaises(ValueError):
                pulses(t, changed, 1.8, 3000, 1)
