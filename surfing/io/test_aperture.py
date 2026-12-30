"""Check receiver shape provenance, knockout cases and measured guards."""

from copy import deepcopy
import json
import unittest

from surfing.io import aperture as ss
from surfing.io import sense2 as rx
from surfing.io.boundary import edges


class ApertureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.summary = json.loads((ss.HERE / "aperture.json").read_text())
        cls.rows = cls.summary["trials"]

    def test_aperture(self):
        self.assertEqual(self.summary["source_sha256"], ss.hashes())
        self.assertEqual(self.summary["revision"], ss.sweep.REV)
        self.assertEqual(len(self.rows), 42)
        for (layout, mv, bias, cell, medium), trial in zip(ss.cases(), self.rows, strict=True):
            self.assertEqual((layout, mv, bias), (trial["layout"], trial["mv"], trial["bias"]))
            self.assertEqual(trial["cell"], ("surf_rx", "surf_rx_sense", "surf_rx_sense2")[cell])
            self.assertEqual(
                {r["gap_ps"] for r in trial["rows"]}, {1200} if medium else {300, 1800}
            )
            self.assertEqual(len(ss.shifts(layout, mv, bias, cell)), 18 if mv else 0)
        env, bounds = ss.envelope(self.rows)
        self.assertEqual(self.summary["envelope"], {"ss": env})
        self.assertEqual(self.summary["measured"], bounds)
        self.assertEqual(bounds["points"], 120)

    def test_adverse_inputs(self):
        def failures(cell, gap):
            return [
                r["width_ps"]
                for t in self.rows
                if t["cell"] == cell and t["layout"] and t["mv"] == -25 and t["bias"]
                for r in t["rows"]
                if "reject" in r and r["gap_ps"] == gap
            ]

        self.assertIn(464, failures("surf_rx", 1800))
        self.assertIn(370, failures("surf_rx_sense", 1800))
        self.assertIn(650, failures("surf_rx_sense2", 300))
        self.assertEqual(failures("surf_rx_sense2", 1200), [])

    def test_reject_bad_trial(self):
        with self.assertRaisesRegex(ValueError, "incomplete"):
            ss.envelope(self.rows[:1])
        for field, value in [
            ("settle_ps", [700, 910]),
            ("contamination_ps", [225, 400]),
            ("recovery_ps", [400, 1201]),
            ("min_dwell_ps", 0),
        ]:
            data = deepcopy(self.rows)
            trial = next(t for t in data if t["cell"] == "surf_rx_sense2")
            trial["rows"][-1][field] = value
            with self.assertRaisesRegex(ValueError, "receiver check failed"):
                ss.envelope(data)

    def test_terminal_shapes(self):
        shapes = json.loads(rx.SHAPES.read_text())
        for corner in rx.GRID:
            supplied = [shapes[corner]]
            if corner == "ss":
                supplied.append(json.loads(ss.SHAPE.read_text()))
            label = "dot4" if corner == "tt" else f"dot4_{corner}"
            dot = json.loads((ss.SURF / f"tile/{label}.json").read_text())
            events = [
                (round(b - a, 3), a, name)
                for pair in dot["pins"]["outputs"]
                for name in pair
                for a, b in zip(
                    dot["edges"][name]["rise_ps"], dot["edges"][name]["fall_ps"], strict=True
                )
            ]
            for shape in supplied:
                self.assertEqual(shape["source_sha256"], dot["samples_sha256"])
                self.assertEqual(len(events), shape["sample_count"])
                self.assertEqual((shape["width_ps"], shape["rise_ps"], shape["pin"]), min(events))
            for _, factor in rx.LOADS:
                for width in rx.GRID[corner][0]:
                    times, high, low = zip(*rx.pulse(corner, factor, width))
                    v = rx.CORNERS[corner].v
                    self.assertTrue(all(a < b for a, b in zip(times, times[1:])))
                    self.assertGreater(max(high), 0.9 * v)
                    self.assertLess(max(low), 0.5 * v)
                    (a, _), (b, _) = edges(times, high, 0.5 * v)
                    self.assertAlmostEqual(a, 0, delta=0.003)
                    self.assertAlmostEqual(b, width, delta=0.003)
        with self.assertRaisesRegex(ValueError, "too short"):
            rx.pulse("tt", 2, 15)

    def test_all_corners(self):
        from hashlib import sha256

        data = json.loads((ss.HERE / "sense2.json").read_text())
        self.assertEqual(data["source_sha256"], rx.hashes())
        self.assertEqual(data["envelope"], rx.RULES)
        self.assertEqual(data["envelope"]["ss"], self.summary["envelope"]["ss"])
        self.assertEqual(data["revision"], ss.sweep.REV)
        self.assertEqual(data["bits"], ss.BITS)
        self.assertEqual(len(data["trials"]), 90)
        for case, row in zip(rx.trials(), data["trials"], strict=True):
            with self.subTest(case=case):
                self.assertEqual(
                    case,
                    tuple(
                        row[k] for k in ("corner", "layout", "mv", "bias", "load_ff", "slew_scale")
                    ),
                )
                text, _, slots, params, _ = rx.deck(*case)
                self.assertEqual(sha256(text.encode()).hexdigest(), row["deck_sha256"])
                self.assertEqual(len(params), 18 if row["mv"] else 0)
                expected = [(w, g) for w, g, *_ in slots]
                self.assertEqual(expected, [(r["width_ps"], r["gap_ps"]) for r in row["rows"]])
        for c in rx.GRID:
            for load, _ in rx.LOADS:
                stats = rx.envelope(data["trials"], c, load)
                self.assertEqual(data["measured"][c][str(load)], stats)
                if load != 9:
                    self.assertTrue(stats["within_limits"])
        self.assertFalse(data["measured"]["tt"]["9"]["within_limits"])
        with self.assertRaisesRegex(ValueError, "incomplete"):
            rx.envelope(data["trials"][1:], "tt", 6)
