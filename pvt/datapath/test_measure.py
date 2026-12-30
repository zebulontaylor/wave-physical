"""Offline checks for PVT bounds, source budgets and re-extraction identity."""

from hashlib import sha256
import unittest
from unittest.mock import patch

if __package__:
    from . import measure
else:
    import measure


class TestGrids(unittest.TestCase):
    def test_reports(self):
        for design in measure.DESIGNS:
            data = measure.read(measure.HERE / f"{design}.json")
            measure.verify(design, data)
            self.assertTrue(all(r["grid_ps"] for r in data["corners"].values()))

    def test_unsafe_code(self):
        data = measure.read(measure.HERE / "tile_cm3100.json")
        row = data["corners"]["ss_n40C_1v60"]
        self.assertEqual(row["grid_ps"], list(range(6300, 7300, 100)))
        row["grid_ps"].insert(0, 3200)
        with self.assertRaisesRegex(ValueError, "incorrect guarded periods"):
            measure.verify("tile_cm3100", data)

    def test_tight_limits(self):
        # At 1 ns the shortest cycle is 994 ps and the shortest half is 494 ps.
        row = dict(setup_ps=1988, max_period_ps=1006, internal_ps=994, pulse_min_period_ps=988,
                   directional_min_period_ps=994, launch_setup_fs=487999, launch_hold_fs=493999,
                   slew_or_cap_violations=False)
        self.assertEqual(measure.grid(row)["grid_ps"], [1000])
        for key, value in row.items():
            with self.subTest(key=key):
                tighter = True if key == "slew_or_cap_violations" else value + (-1 if key == "max_period_ps" else 1)
                trial = {**row, key: tighter}
                self.assertEqual(measure.grid(trial)["grid_ps"], [])

    def test_library_hash(self):
        data = measure.read(measure.HERE / "binary_dot.json")
        data["corners"]["ss_100C_1v60"]["lib_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "input hashes"):
            measure.verify("binary_dot", data)

    def test_delayed_launch(self):
        data = measure.read(measure.HERE / "tile_r3.json")
        row = data["corners"]["ff_n40C_1v95"]
        self.assertLess(row["launch_setup_fs"], 0)
        self.assertIn(1900, row["grid_ps"])
        row["launch_hold_fs"] += 1
        with self.assertRaisesRegex(ValueError, "launch slacks differ"):
            measure.check_launch(measure.DESIGNS["tile_r3"], "ff", row)


class TestExtraction(unittest.TestCase):
    def test_only_the_stamp_can_change(self):
        prefix, body = b'*SPEF "ieee 1481-1999"\n*DESIGN "wave"\n', b'*D_NET net 0.002\n'
        stamp = b'*DATE "12:00:00 Wednesday January 1, 2025"\n'
        original = prefix + stamp + body
        updated = original.replace(b"12:00", b"12:01")
        signature = sha256(prefix + body).hexdigest()
        with patch.dict(measure.SPEF_WITHOUT_DATE, wave=signature):
            for text in (original, updated):
                self.assertEqual(measure.spef_hash("wave", text), sha256(text).hexdigest())
            for wrong in (updated.replace(b"0.002", b"0.003"), updated.replace(b"wave", b"wave1"),
                          updated.replace(b"\n", b"\r\n"), updated + stamp, prefix + body + stamp,
                          updated.replace(b"2025", b'2025" *BAD "'), updated[:-1]):
                with self.subTest(contents=wrong), self.assertRaises(ValueError):
                    measure.spef_hash("wave", wrong)
