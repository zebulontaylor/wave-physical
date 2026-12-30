from copy import deepcopy
from itertools import product
from pathlib import Path
import unittest

from build import check_ages, replicate
from cuts import insert, schedule
from stages import bounds, check_graph, read
from test_tile_map import fixture


class CutTest(unittest.TestCase):
    def test_shift_chains_are_shared_until_consumers_diverge(self):
        kernel = fixture()
        cells = kernel["cells"]
        # The first parity drives a stage-1 gate, two stage-2 gates and
        # its own capture. The other nine bits need the same pipeline age.
        for i in (1, 2, 3):
            gate = cells[f"_join{i}"] = deepcopy(cells["_xor0"])
            gate["connections"] = dict(A=[77], B=[77+i], X=[100+i])
            cells[f"_out{i}"]["connections"]["D"] = [100+i]
        plan = {name: 2 if name.startswith("_out") else 0 for name in cells}
        plan.update(_join1=1, _join2=2, _join3=2)
        tile = replicate(kernel)
        widths = insert(tile, plan, 3)
        self.assertEqual(widths, [64, 40, 40, 40])
        check_ages(tile, widths)
        check_graph(replicate(kernel), tile, 1)
        pins = {key: gate["connections"] for key, gate in tile["cells"].items()}
        self.assertEqual(pins["d00_out0"]["D"], pins["d00_join2"]["A"])
        self.assertEqual(pins["d00_join2"]["A"], pins["d00_join3"]["A"])
        pins["d00_join3"]["A"] = pins["d00_join1"]["A"]
        with self.assertRaisesRegex(ValueError, "unaligned"):
            check_ages(tile, widths)

    def test_wrong_clock_and_same_age_operand_swap(self):
        kernel = fixture()
        tile = replicate(kernel)
        plan, estimate, count = schedule(kernel, 3)
        self.assertEqual(count, 20)
        self.assertEqual(max(estimate), 1090)
        widths = insert(tile, plan, 3)
        check_ages(tile, widths)
        cells = tile["cells"]
        cells["d00_out0"]["connections"]["D"] = cells["d00_out1"]["connections"]["D"]
        check_ages(tile, widths)
        with self.assertRaisesRegex(ValueError, "operand"):
            check_graph(replicate(kernel), tile, 1)
        cells["m1_0"]["connections"]["CLK"] = [12345]
        with self.assertRaisesRegex(ValueError, "clock"):
            check_ages(tile, widths)

    def test_cost_matches_exhaustive_reconvergent_cuts(self):
        kernel = fixture()
        cells = kernel["cells"]
        # Four first-stage inputs feed a chain. A second branch reuses
        # the first intermediate, so counting each edge would overcharge.
        fanins = [(77, 78), (90, 79), (91, 80), (92, 90), (93, 90)]
        for i, (a, b) in enumerate(fanins):
            gate = cells[f"_join{i}"] = deepcopy(cells["_xor0"])
            gate["connections"] = dict(A=[a], B=[b], X=[90+i])
        cells["_out0"]["connections"]["D"] = [94]
        options = []
        for placement in product((0, 1), repeat=len(fanins)):
            stage = dict.fromkeys(range(77, 87), 0)
            delay = dict.fromkeys(stage, 1090)
            cuts = set(range(78, 87))
            for i, (a, b) in enumerate(fanins):
                v = 90 + i
                stage[v] = placement[i]
                if max(stage[a], stage[b]) > stage[v]:
                    break
                cuts.update(u for u in (a, b) if stage[u] != stage[v])
                delay[v] = 250 + max(delay[u] if stage[u] == stage[v] else 530 for u in (a, b))
            else:
                if stage[94] == 0:
                    cuts.add(94)
                options.append((max(delay.values()), len(cuts)))
        _, stages, total = schedule(kernel, 2)
        self.assertEqual((max(stages), total), min(options))

    def test_cost_and_direction(self):
        kernel = fixture()
        for k, extra in [(1, 0), (3, -1), (2.5, 0)]:
            with self.assertRaises(ValueError):
                schedule(kernel, k, extra)
        plan, _, _ = schedule(kernel, 4)
        plan["_out0"] = 0
        plan["_xor0"] = 1
        with self.assertRaisesRegex(ValueError, "backward"):
            insert(replicate(kernel), plan, 4)

    def test_stage_endpoints(self):
        rows = [dict(name=f"{name}/D:{edge}", setup_ps=40, hold_ps=-15, early_ps=100, late_ps=900)
                for name in ("m1_0", "d01_13_") for edge in ("rise", "fall")]
        rows[0]["late_ps"] += 1
        stages = bounds({"endpoints": rows}, [2, 1, 1], 20)
        self.assertEqual([s["setup_floor_ps"] for s in stages], [961, 960])
        self.assertEqual(stages[1]["hold_slack_ps"], 95)
        for bad in [rows[:3], rows + rows[:1]]:
            with self.assertRaises(ValueError):
                bounds({"endpoints": bad}, [2, 1, 1], 20)


class ArchivedTest(unittest.TestCase):
    def test_stage_limits_agree_with_routed_paths(self):
        here = Path(__file__).resolve().parent
        results = read(here / "stages.json")
        source = results["compact_cut15"]["kernel_sha256"]
        for name, report in results.items():
            with self.subTest(name=name):
                route = read(here.parent / "route" / f"{name}.json")
                self.assertEqual(report["kernel_sha256"], source)
                self.assertEqual(report["tile_map_sha256"], route["tile_map_sha256"])
                self.assertEqual(report["timing_sha256"], route["sha256"]["timing.json"])
                self.assertEqual(report["stage_widths"], route["stage_widths"])
                self.assertTrue(report["proof"]["equivalent"])
                self.assertEqual(report["proof"]["registers"], sum(report["stage_widths"]))
                self.assertEqual(report["proof"]["capture_edge"], route["cycles"] + 1)
                self.assertEqual(report["corners"].keys(), route["corners"].keys())
                for corner, record in report["corners"].items():
                    target = route["corners"][corner]["window"]
                    stages = record["stages"]
                    self.assertEqual(len(stages), route["cycles"])
                    self.assertEqual(max(s["setup_floor_ps"] for s in stages), target["data_floor_ps"])
                    self.assertEqual(min(s["hold_slack_ps"] for s in stages) >= 0, target["feasible"])
                    for key in ("pulse_floor_ps", "min_period_ps", "feasible"):
                        self.assertEqual(record[key], target[key])


if __name__ == "__main__":
    unittest.main()
