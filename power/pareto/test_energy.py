import unittest
from tempfile import TemporaryDirectory
from pathlib import Path

from energy import HERE, compare, digest, read, validate
from eligible import candidates, first_common


class PairTest(unittest.TestCase):
    def test_unique_shared_period(self):
        by_name = {r["design"]: r for r in candidates()}
        wave = by_name["tile_k3b"]
        self.assertEqual(first_common(wave, by_name["pipe3"]), wave["max_period_ps"])
        self.assertEqual(wave["max_period_ps"], 1910)
        self.assertIsNone(first_common(wave, by_name["pipe3a"]))

    def test_pair(self):
        out = HERE / "results"
        pair = compare(out)
        self.assertEqual(read(out / "summary.json"), pair)
        self.assertEqual(pair["registered"]["midpoint_flops"], 268)
        self.assertEqual(pair["wave"]["delay_cells"], 1104)
        self.assertEqual(pair["wave"]["result_q_changes"], pair["registered"]["result_q_changes"])

    def test_shared_grid(self):
        out = HERE / "results/grid"
        pair = compare(out)
        self.assertEqual(read(out / "summary.json"), pair)
        self.assertEqual(pair["registered"]["midpoint_flops"], 336)
        self.assertEqual(pair["registered"]["latency_ps"], 7600)
        self.assertEqual(pair["wave"]["latency_ps"], 5700)
        self.assertIsNone(pair["wave"]["stress_slack_fs"])
        self.assertGreater(pair["registered"]["stress_slack_fs"], 0)

    def test_reject_different_schedule_or_trace(self):
        out = HERE / "results/wave"
        point = read(out / "point.json")
        with self.assertRaisesRegex(ValueError, "outside"):
            validate(out, dict(point, period_ps=1911))
        point["sha256"]["power_q.log"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "stream"):
            validate(out, point)

    def test_leakage_change_exceeds_rounding_bound(self):
        out = HERE / "results/wave"
        point = read(out / "point.json")
        with TemporaryDirectory() as temp:
            copy = Path(temp)
            for name in ("activity.txt", "instances.rpt", "caps.tsv"):
                (copy / name).symlink_to(out / name)
            changed = copy / "power.rpt"
            content = (out / "power.rpt").read_text()
            changed.write_text(content.replace("6.68800348e-09", "6.68900348e-09"))
            point["sha256"]["power.rpt"] = digest(changed)
            with self.assertRaisesRegex(ValueError, "power breakdown"):
                validate(copy, point)
