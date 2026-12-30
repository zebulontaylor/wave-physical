"""Check independent spread targets and projected throughput per area."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.single_rail import compact, screen


def measure(folder, liberty, relay):
    return dict(variant=folder.name, area_um2=3000, min_period_ps=2000,
                area_period_um2_us=6)


class ScreenTest(unittest.TestCase):
    def test_core_grid(self):
        # The saved two-bank layout has 171 sites across 28 rows.
        self.assertEqual(screen.projected_core_um2(2939.07, screen.WEAK_UTIL), 5990.7456)

    def test_frontier(self):
        variants = [
            dict(variant=name, area_um2=area, min_period_ps=period)
            for name, area, period in [
                ("fast", 4000, 1000), ("slow", 2000, 1500),
                ("dominated", 4100, 1200), ("tie", 4000, 1000),
                ("same_speed", 3000, 1500),
            ]
        ]
        report = dict(variants=variants)
        screen.rank(report, screen.WEAK_UTIL)
        self.assertEqual(set(report["pareto"][:2]), {"fast", "tie"})
        self.assertEqual(report["pareto"][2:], ["slow"])
        best = variants[0]
        self.assertEqual(best["variant"], "slow")
        self.assertEqual(best["tile_cell_um2"], 8000)
        self.assertAlmostEqual(best["gtiles_s_mm2"], 1e9 / (1500 * 8000))
        self.assertAlmostEqual(best["gdots_s_mm2"], 1e9 / (1500 * best["estimated_core_um2"]))

    def test_sweep(self):
        with (TemporaryDirectory() as tmp, patch.object(screen.mapper, "compile_dot"),
              patch.object(screen, "measure", side_effect=measure),
              patch.object(screen.balance, "balance", return_value=dict(edits=[1])) as balance):
            root = Path(tmp)
            legacy = screen.screen(root / "legacy", None, [2], [14], [1500], None, 14)
            self.assertEqual([v["variant"] for v in legacy["variants"]], ["b2d14", "b2d14s1500"])
            self.assertNotIn("pareto", legacy)
            self.assertTrue(balance.call_args.kwargs["skip_first"])
            balance.reset_mock()
            result = screen.screen(root / "sweep", None, [3], [9], [900, 1050], None, 14,
                                   first_spreads=[1100, 1200])
            self.assertEqual(len(result["variants"]), 5)
            self.assertEqual([call.kwargs["first_spread"] for call in balance.call_args_list],
                             [1100, 1100, 1200, 1200])
            self.assertEqual([call.kwargs["spread"] for call in balance.call_args_list],
                             [900, 1050, 900, 1050])
            self.assertEqual(balance.call_args.args[1].name, "b3d9f1200s1050")

    def test_compact_sweep(self):
        with (TemporaryDirectory() as tmp, patch.object(compact, "compile_dot") as compile_dot,
              patch.object(screen, "measure", side_effect=measure),
              patch.object(screen.balance, "balance", return_value=dict(edits=[1])) as balance):
            root = Path(tmp)
            compile_dot.side_effect = [ValueError("need at least 15 levels across the stages"), None]
            result = screen.screen(root / "compact", None, [3], [4, 5], [800, 900], None, 14,
                                   compact=True)
            self.assertTrue(result["compact"])
            self.assertEqual([v["variant"] for v in result["rejected"]], ["b3d4"])
            self.assertEqual(result["pareto"], ["b3d5", "b3d5s800", "b3d5s900"])
            self.assertEqual([call.kwargs["first_spread"] for call in balance.call_args_list], [800, 900])
            compile_dot.side_effect = None
            screen.screen(root / "override", None, [3], [5], [800], None, 14,
                          compact=True, first_spreads=[790])
            self.assertEqual(balance.call_args.kwargs["first_spread"], 790)
            self.assertEqual(balance.call_args.args[1].name, "b3d5f790s800")

    def test_failed_proof_stops_sweep(self):
        with (TemporaryDirectory() as tmp, patch.object(compact, "compile_dot",
              side_effect=ValueError("ABC did not prove equivalence"))):
            with self.assertRaisesRegex(ValueError, "did not prove equivalence"):
                screen.screen(Path(tmp) / "compact", None, [3], [5], [800], None, 14, compact=True)
