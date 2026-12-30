"""Recompute paired pulse comparisons without a routing build or ngspice."""

import json
import unittest

from surfing.estimated_wire.compare import ACTUAL, circuit, enabled, score
from surfing.estimated_wire.reset import safety
from surfing.estimated_wire.run import HERE, MODES, PERIODS, wire_model


def archive(name):
    return json.loads((HERE / f"{name}.json").read_bytes())


class RC(unittest.TestCase):
    def setUp(self):
        self.graph = dict(
            ports={}, branches={}, nets={"q": {"src:q": "output", "a:d": "input", "b:d": "input"}}
        )
        self.pred = dict(
            rc={"q": dict(cap_ff=8, driver="src:q", sinks=["b:d", "a:d"])}, sink_r={"a:d": 4, "b:d": 6}
        )

    def test_parallel_paths_conserve_total_capacitance(self):
        parts, stats = wire_model(self.graph, self.pred)
        self.assertEqual(stats["ground_ff"], 8)
        self.assertEqual(
            [x.split()[1:] for x in parts],
            [
                ["q", "0", "4f"],
                ["q", "pin_a_d", "4"],
                ["pin_a_d", "0", "2f"],
                ["q", "pin_b_d", "6"],
                ["pin_b_d", "0", "2f"],
            ],
        )

    def test_reject_wrong_pin_missing_or_negative_wire(self):
        for paths in ({"a:d": 4}, {"a:d": 4, "b:d": -1}, {"a:d": 4, "b:d": 6, "c:d": 3}):
            with self.assertRaises(ValueError):
                wire_model(self.graph, dict(self.pred, sink_r=paths))
        self.pred["rc"]["q"]["driver"] = "a:d"
        with self.assertRaisesRegex(ValueError, "terminals"):
            wire_model(self.graph, self.pred)

    def test_assisted_paths(self):
        self.assertEqual(enabled({"op": "sand"}, [(10, 90), (30, 70)], [0, 1]), (10, 90))
        self.assertEqual(enabled({"op": "sand"}, [(10, 90), (30, 70)], [1, 1]), (30, 70))
        self.assertEqual(enabled({"op": "smaj"}, [(20, 80), (30, 70), (10, 90)], [0, 0, 0]), (20, 80))
        self.assertEqual(enabled({"op": "sxor3"}, [(20, 80), (30, 70), (10, 90)], [0, 0, 0]), (30, 70))

    def test_reset_uses_paired_optimism(self):
        est = {("a", 1): dict(volts=0.12), ("b", 1): dict(volts=0.01)}
        actual = {("a", 1): dict(volts=0.10), ("b", 1): dict(volts=0.07)}
        r = safety({600: (est, actual)})
        self.assertEqual((r["allowance_v"], r["pair"]), (0.06, "b"))


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graph = circuit("cut2", 480, name="dot4")["graph"]

    def test_transfer(self):
        plans = archive("forecast")["runs"]
        result = archive("results")
        self.assertEqual(result["seed"]["changed"], 163)
        self.assertEqual(result["seed"]["tx_changed"], 26)
        for period in PERIODS:
            data = archive(f"edges{period}")
            reference = json.loads((ACTUAL / f"tight{period}_coupled.json").read_bytes())
            actual = data["coupled"]
            self.assertEqual(reference["samples_sha256"], actual["samples_sha256"])
            for mode in MODES:
                self.assertEqual(data[mode]["fixture_sha256"], actual["fixture_sha256"])
                self.assertEqual(data[mode]["deck_sha256"], plans[f"{mode}{period}"]["deck_sha256"])
            rows = score(data, self.graph)
            self.assertEqual(rows, result["trials"][str(period)])
            self.assertFalse(rows["tiny"]["guarded_on_actual_ps"])
            self.assertTrue(rows["placed"]["guarded_on_actual_ps"])
            for row in rows.values():
                self.assertFalse(row["invalid_pairs"])
            self.assertEqual(rows["placed"]["residuals"]["receivers_rise"]["paired"], 60)
            self.assertEqual(rows["placed"]["residuals"]["assist_overlap"]["paired"], 1452)

    def test_repeated_placement(self):
        tile = archive("loads")["tile"]
        rows = tile["copies"]
        self.assertEqual(len({r["signals"]["yf"]["estimated_ff"] for r in rows}), 1)
        self.assertEqual(max(rows, key=lambda r: r["signals"]["yf"]["actual_ff"])["gate"], 332)
        self.assertEqual([r["gate"] for r in rows if r["last_reset"]["volts"] >= 0.18], [574])
        largest = {row["net"] for row in tile["actual_top10"]}
        self.assertFalse(largest.intersection(tile["placed_top10"]))
        self.assertTrue({"n332", "n574", "n180"} <= largest.intersection(tile["guide_top10"]))

    def test_faster_held_out_point(self):
        samples = archive("stress_edges")
        plan = archive("stress_plan")
        self.assertEqual(plan["deck_sha256"], samples["placed"]["deck_sha256"])
        self.assertNotIn(560, plan["training_periods_ps"])
        result = archive("stress_results")
        warning = result.pop("reset")
        self.assertEqual(result, score(samples, self.graph))
        self.assertEqual(result["placed"]["errors"], {"fast_runt": 8})
        self.assertFalse(result["placed"]["guarded_on_actual_ps"])
        self.assertEqual(result["placed"]["coupled_q_reads"][0]["bad_bits"], [0, 0, 1])
        self.assertEqual(warning["calibration"]["observations"], 12750)
        self.assertLess(warning["raw_worst"]["volts"], 0.18)
        self.assertGreater(warning["adjusted_v"], 0.18)
        self.assertEqual(warning["actual_misses"], 4)
        self.assertGreater(warning["actual_worst"]["volts"], warning["adjusted_v"])

    def test_changed_placement(self):
        plan = archive("matched_plan")
        for period in (600, 560):
            edges = archive(f"matched{period}_edges")
            result = archive(f"matched{period}_results")
            warning = result.pop("reset")
            self.assertEqual(edges["placed"]["deck_sha256"], plan[str(period)]["deck_sha256"])
            self.assertEqual(edges["placed"]["fixture_sha256"], edges["coupled"]["fixture_sha256"])
            self.assertEqual(result, score(edges, self.graph))
            self.assertTrue(result["placed"]["guarded_on_actual_ps"])
            self.assertEqual(result["coupled"]["verdict"], "fail")
            self.assertEqual(warning["screen_warning"], period == 560)
            self.assertLess(warning["adjusted_v"], warning["actual_worst"]["volts"])

    def test_full_tile_transfer(self):
        report = archive("tile_results")
        placed, actual = report["placed"], report["coupled"]
        self.assertEqual(placed["deck_sha256"], archive("tile_plan")["deck_sha256"])
        self.assertEqual(placed["fixture_sha256"], actual["fixture_sha256"])
        self.assertEqual(placed["verdict"], "pass")
        self.assertEqual(actual["errors"], {"data_overlap": 1, "sink_overlap": 2})
        self.assertEqual(placed["guarded_on_actual_ps"], [1940])
        self.assertEqual(placed["coupled_q_reads"][1]["bad_bits"], [0, 0, 2])
        loads = archive("loads")["tile"]
        self.assertEqual(loads["samples_sha256"], actual["sample_sha256"])
        for copy in loads["copies"]:
            self.assertEqual(copy["last_reset"], actual["copies"][str(copy["gate"])]["last_reset"])
        self.assertLess(placed["copies"]["574"]["last_reset"]["volts"], 0.001)
        self.assertGreater(actual["copies"]["574"]["last_reset"]["volts"], 0.18)
