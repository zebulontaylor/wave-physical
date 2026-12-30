import unittest

from tile import BOUNDS, HERE, compare, guarded, read, verify_point

SAVED = HERE / "results/tile"


class TileTest(unittest.TestCase):
    def test_full_summary(self):
        rows = compare(SAVED)
        self.assertEqual(rows, read(SAVED / "summary.json"))
        for tag, row in rows.items():
            self.assertLess(row["wave"]["period_ps"], row["pipe"]["period_ps"])
            if tag == "ss":
                self.assertNotIn("matched_wave", row)
                self.assertNotIn("matched_change_pct", row)
            else:
                self.assertEqual(row["matched_wave"]["period_ps"], row["pipe"]["period_ps"])

    def test_matched_tt(self):
        for variant in ("pipe", "wave"):
            path = SAVED / f"{variant}_tt_3200"
            row = read(path / "point.json")
            for name, value in verify_point(path, row).items():
                self.assertAlmostEqual(value, row["groups"][name])

    def test_wrong_q_hash_or_activity(self):
        path = SAVED / "wave_tt_3200"
        row = read(path / "point.json")
        row["sha256"]["power_q.log"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "output sequence"):
            verify_point(path, row)
        row = read(path / "point.json")
        row["switching_w"] *= 0.95
        with self.assertRaisesRegex(ValueError, "switching_w"):
            verify_point(path, row)
        row = read(path / "point.json")
        row["receiver_d_transitions"] -= 1
        with self.assertRaisesRegex(ValueError, "receiver transitions"):
            verify_point(path, row)

    def test_no_shared_slow_period(self):
        for variant, valid, invalid in (("wave", 13000, 13500), ("pipe", 13500, 13000)):
            hashes = read(BOUNDS[variant])["sha256"]
            self.assertTrue(guarded(variant, "ss", valid, hashes))
            with self.assertRaisesRegex(ValueError, "timing bound"):
                guarded(variant, "ss", invalid, hashes)

    def test_routed_identity(self):
        hashes = read(BOUNDS["wave"])["sha256"]
        hashes["routed.spef"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "layout"):
            guarded("wave", "tt", 3200, hashes)
