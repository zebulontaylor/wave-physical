"""Check saved waveforms' measurements and exercise the edge checks offline."""

from copy import deepcopy
from hashlib import sha256
import json
import unittest

from surfing.io import boundary as io


class BoundaryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((io.HERE / "results.json").read_text())

    def test_sources(self):
        self.assertEqual(self.data["revision"], io.sweep.REV)
        self.assertEqual(
            self.data["source_sha256"],
            {p: sha256((io.SURF / p).read_bytes()).hexdigest() for p in io.SOURCES},
        )
        self.assertEqual(self.data["bits"], io.BITS)
        self.assertEqual(self.data["envelope"], io.ENVELOPE)

    def test_connected(self):
        for k, first in (("tt", 500), ("ff", 315), ("ss", 1500)):
            with self.subTest(corner=k):
                rows = self.data["paths"][k]
                self.assertEqual(
                    [r["period_ps"] for r in rows],
                    [io.CORNERS[k].period * p // 100 for p in io.PERIOD_PCT],
                )
                self.assertEqual(rows[0]["reject"], "f1 count")
                self.assertEqual(rows[0]["rise_count"]["f1"], 1)
                self.assertGreater(rows[0]["rise_count"]["t"], io.BITS.count("1"))
                for row in rows[1:]:
                    self.assertEqual(row["sampled_q"]["f5"], io.BITS)
                    if row["period_ps"] < first:
                        self.assertEqual(row["reject"], "d changed during launch")
                        self.assertLess(row["d_hold_ps"], 0)
                        continue
                    self.assertNotIn("reject", row)
                    for field in ("d_setup_ps", "d_hold_ps", "setup_ps", "hold_ps", "clear_ps"):
                        self.assertGreater(row[field], 0)
                    self.assertLess(row["buffer_recovery_ps"][1], row["period_ps"])
                    self.assertGreaterEqual(row["rx_width_ps"][0], io.ENVELOPE[k]["min_width_ps"])
                    self.assertGreaterEqual(row["rx_gap_ps"], io.ENVELOPE[k]["min_gap_ps"])
                self.assertEqual(rows[-1]["sampled_q"]["f2"], "0" + io.BITS[:-1])
        self.assertIn("x", self.data["paths"]["ss"][-1]["sampled_q"]["f4"])

    def test_receiver(self):
        io.check_limits(self.data)
        for k, last_fail in (("tt", 90), ("ff", 48), ("ss", 255)):
            with self.subTest(corner=k):
                rows = self.data["receiver"][k]
                self.assertEqual(len(rows), 15)
                self.assertEqual(max(r["width_ps"] for r in rows if "reject" in r), last_fail)
                env = io.ENVELOPE[k]
                self.assertIn(
                    (env["min_width_ps"], env["min_gap_ps"]),
                    [(r["width_ps"], r["gap_ps"]) for r in rows if "reject" not in r],
                )

    def test_unsafe_bounds(self):
        bad = deepcopy(self.data)
        bad["receiver"]["tt"][-1]["settle_ps"][1] = 250
        with self.assertRaisesRegex(ValueError, "receiver delay"):
            io.check_limits(bad)

    def test_bad_rails(self):
        t = [0, 1, 2, 3, 4]
        with self.assertRaisesRegex(ValueError, "runt"):
            io.pulse_times(t, [0, 0.7, 0.8, 0, 0], 1, "t")
        with self.assertRaisesRegex(ValueError, "did not reset"):
            io.pulse_times(t, [0, 1, 0.25, 1, 0], 2, "f")
        with self.assertRaisesRegex(ValueError, "overlap"):
            io.dual_times(t, {"t": [0, 1, 1, 0, 0], "f": [0, 0, 1, 1, 0]}, "", "10")
        with self.assertRaisesRegex(ValueError, "order"):
            io.dual_times(t, {"t": [0, 1, 0, 0, 0], "f": [0, 0, 0, 1, 0]}, "", "01")

    def test_static_hold(self):
        t = [0, 1, 2, 3, 4, 5]
        self.assertEqual(len(io.measure_changes(t, [0, 0, 1, 1, 1, 1], "11", [1, 4])), 1)
        with self.assertRaisesRegex(ValueError, "glitch"):
            io.measure_changes(t, [0, 0, 1, 0.8, 1, 1], "11", [1, 4])
        with self.assertRaisesRegex(ValueError, "before data"):
            io.measure_changes(t, [0, 0, 1, 1, 1, 1], "1", [2])


if __name__ == "__main__":
    unittest.main()
