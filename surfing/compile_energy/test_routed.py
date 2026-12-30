"""Audit cross-library selection and rejected settings without SPICE or OpenROAD."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.compile_energy import routed
from surfing.compile_route import ranking
from surfing.wires.report import digest

SURF = Path(__file__).resolve().parents[1]
HERE = SURF/"compile_energy/evidence/routed"
CONTROL = SURF/"compile/evidence/routed_place"
ROUTES = SURF/"compile_route/evidence/routes"


class RoutedSelection(unittest.TestCase):
    def setUp(self):
        self.record = ranking.read(HERE/"selection.json")
        self.shared = self.record["shared"]
        self.rows = self.record["candidates"]

    def test_archived_selection(self):
        self.assertEqual(self.record["objective"], ranking.OBJECTIVE)
        self.assertEqual(ranking.select(self.rows, self.shared["step_ps"]), self.record["selection"])
        self.assertEqual(self.record["selection"]["winner"], "weak")
        for key, label, train in (("folded", "place", CONTROL/"add8_wave_tt.json"),
                                  ("weak", "weak_place", HERE/"add_train.json")):
            row = self.rows[key]
            file = ROUTES/f"add8_wave_{label}.json"
            audit = ranking.read(file)
            result = ranking.read(train)
            self.assertEqual(digest(file), row["audit_sha256"])
            self.assertEqual(digest(train), row["training_sha256"])
            for name in ("samples_sha256", "deck_sha256", "profile", "verdict", "errors"):
                self.assertEqual(row[name], result[name])
            for name in ("corner", "graph_sha256", "source", "step_ps", "ngspice"):
                self.assertEqual(result[name], self.shared[name])
            self.assertEqual(row["physical"], dict(ranking.physical(audit), cell_um2=audit["cell_area_um2"]))
            self.assertEqual(row["cells_sha256"], audit["sha256"]["cells.lef"])
            self.assertEqual(self.shared["netlist_sha256"], audit["sha256"]["graph.v"])
            self.assertEqual(row["spef_sha256"], result["annotation"]["spef_sha256"])
            self.assertEqual(row["spef_sha256"], audit["sha256"]["routed.spef"])
            self.assertEqual(result["includes_sha256"],
                             self.shared["models"] | {f"{key}.spice": row["logic_sha256"]})
            self.assertEqual(round(result["energy_pj"]/len(result["expected"]), 7), row["pj_per_launch"])
            self.assertTrue(any(a+20 <= row["read_ps"] <= b-20 for a,b in result["common_q_bands_ps"]))

    def test_historical_burst_and_challenge(self):
        base = ranking.read(CONTROL/"add8_wave_tt_holdout.json")
        weak = ranking.read(HERE/"add_test.json")
        for field in ("source", "expected", "graph_sha256", "cells", "read_ps"):
            self.assertEqual(base[field], weak[field])
        self.assertLess(weak["energy_pj"], base["energy_pj"])
        new = ranking.read(HERE/"challenge.json")
        rows = routed.emit.vectors(HERE/"challenge.hex")
        self.assertEqual(rows, list(zip(new["source"]["words"], new["expected"], strict=True)))
        self.assertTrue(all((x >> 8)+(x & 255) == y for x,y in rows))
        seen = self.shared["source"]["words"] + base["source"]["words"]
        self.assertTrue(set(seen).isdisjoint(new["source"]["words"]))
        for result in (weak, new):
            self.assertEqual(result["annotation"]["spef_sha256"], self.rows["weak"]["spef_sha256"])
            self.assertEqual(result["read_ps"], self.record["fixed_read_ps"])
            self.assertTrue(result["q"]["fixed"])
            self.assertGreaterEqual(min(result["q"]["margin_ps"]), 20)
        intervals = ranking.read(HERE/"add_intervals.json") + ranking.read(HERE/"challenge_intervals.json")
        for result, part in zip((base, weak, new), intervals, strict=True):
            self.assertEqual(result["verdict"], "pass")
            self.assertFalse(result["errors"])
            self.assertEqual(result["samples_sha256"], part["samples_sha256"])
            cycles = part["cycles_pj"]
            self.assertAlmostEqual(result["energy_pj"], part["before_pj"]+sum(cycles)+part["tail_pj"],
                                   delta=1e-5)
            active = cycles[part["occupied_start"]:]
            self.assertAlmostEqual(part["occupied_pj"], sum(active)/len(active), delta=1e-6)

    def test_weak_preflight(self):
        plan = ranking.read(HERE/"dot_tx2_plan.json")
        test = ranking.read(HERE.parent/"weak_dot_test.json")
        self.assertEqual(plan["profile"], test["profile"])
        self.assertEqual(plan["counts"], test["cells"])
        self.assertEqual(plan["met2_edge_conflicts"], 0)
        self.assertEqual(plan["counts"]["surf_tx2"], 32)
        self.assertEqual(plan["physical_cells"], sum(plan["counts"].values()))
        self.assertNotIn("routed", plan)

    def test_short_pulse_and_threshold_split(self):
        short = ranking.read(HERE/"short_test.json")
        original = ranking.read(HERE/"add_test.json")
        self.assertEqual(original["source"] | {"high_ps": 265}, short["source"])
        for key in ("graph_sha256", "read_ps", "expected", "includes_sha256"):
            self.assertEqual(short[key], original[key])
        for key in ("graph_sha256", "spef_sha256", "coupling_caps", "connected_pins"):
            self.assertEqual(short["annotation"][key], original["annotation"][key])
        self.assertEqual(short["q"]["margin_ps"], original["q"]["margin_ps"])
        self.assertLess(short["energy_pj"], original["energy_pj"])
        by_width = {}
        for name, width in (("short", "265"), ("add", "360")):
            stress = ranking.read(HERE/f"{name}_stress.json")
            self.assertEqual(stress["frozen_sha256"], digest(HERE/f"{name}_test.json"))
            self.assertEqual(stress["spef_sha256"], original["annotation"]["spef_sha256"])
            self.assertEqual(stress["passed"], {width: width == "265"})
            by_width[width] = stress["trials"]
        for label in ("d25", "t25"):
            self.assertEqual(by_width["360"][label]["model"], by_width["265"][label]["model"])
            slow = by_width["360"][label]["widths_ps"]["360"]
            fast = by_width["265"][label]["widths_ps"]["265"]
            self.assertEqual(fast["verdict"], "pass")
            self.assertFalse(fast["errors"])
            self.assertEqual(slow["q_bad_bits"], 0)
            self.assertEqual(slow["verdict"], "fail" if label == "t25" else "pass")
            if label == "t25":
                self.assertEqual(slow["errors"], {"driver": 1, "logic_input": 1})
                self.assertEqual(slow["joint_low_ps"]["logic_input"], 0)
                self.assertGreater(fast["joint_low_ps"]["logic_input"], 0)

    @patch.object(routed, "inspect")
    def test_cross_trial_changes(self, inspect):
        a, b = self.rows.values()
        for key in ("netlist_sha256", "graph_sha256", "source", "models", "ngspice"):
            inspect.side_effect = [(self.shared, a), (self.shared | {key: None}, b)]
            with self.assertRaisesRegex(ValueError, "differ"):
                routed.compare(None, None, [(None, None)]*2)
        inspect.side_effect = [(self.shared, a)]*2
        with self.assertRaisesRegex(ValueError, "one routed candidate"):
            routed.compare(None, None, [(None, None)]*2)

    @patch.object(routed, "inspect")
    def test_veto_before_holdout(self, inspect):
        rows = deepcopy(self.rows)
        for row in rows.values():
            row.update(verdict="fail", errors={"reset": 1})
        inspect.side_effect = [(self.shared, row) for row in rows.values()]
        with TemporaryDirectory() as tmp:
            out = Path(tmp)/"run"
            self.assertFalse(routed.search(None, None, [(None, None)]*2, out, holdout=out/"absent.hex"))
            self.assertIsNone(ranking.read(out/"selection.json")["selection"]["winner"])

    @patch.object(routed, "circuit")
    @patch.object(routed.ranking, "measure")
    @patch.object(routed.check, "measure")
    def test_stale_raw_trace(self, check, measure, circuit):
        measure.return_value = {}, {}
        check.return_value = dict(ranking.read(HERE/"add_train.json"), energy_pj=0)
        with patch.object(ranking, "read", return_value=ranking.read(HERE/"add_train.json")):
            with self.assertRaisesRegex(ValueError, "trace"):
                routed.inspect(None, None, HERE, HERE, None)
