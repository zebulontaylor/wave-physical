import json
from pathlib import Path
import unittest

from surfing.power_opt import budget, clock, sense

HERE = Path(__file__).resolve().parent


class ProbeTest(unittest.TestCase):
    def test_partition(self):
        row = json.loads((HERE/"budget.json").read_text())
        budget.validate(row)
        self.assertEqual(sum(v["nets"] for v in row["tile_wire"].values()), 3204)
        self.assertEqual(len(row["pj"]["occupied"]), 30)
        del row["pj"]["occupied"]["sbuf_assist"]
        with self.assertRaisesRegex(ValueError, "incomplete energy"):
            budget.validate(row)

    def test_changed_event(self):
        row = json.loads((HERE/"budget.json").read_text())
        row["audit"]["max_shift_ps"] = 1
        with self.assertRaisesRegex(ValueError, "probe run changed"):
            budget.validate(row)

    def test_shared_rail(self):
        deck = "Vdd vdd 0 1.8\nXl2 d clk 0 0 vdd vdd q dlxtn_1\n.save i(vdd)\n"
        common, _, sensors = sense.instrument(deck, {})
        self.assertEqual(sensors, ["launch"])
        self.assertIn("Vmon_launch vdd rail_launch 0", common)
        fixed, _, _ = sense.instrument(deck, {}, independent=True)
        self.assertIn("Vmon_launch 0 rail_launch -1.8", fixed)
        self.assertIn("0 0 rail_launch rail_launch q", fixed)
        with self.assertRaisesRegex(ValueError, "unsensed VDD"):
            sense.instrument(deck + "Rbad vdd 0 1k\n", {})

    def test_assign_drain_and_source(self):
        self.assertEqual(sense.role("M0 yt fast vdd 0 nfet".split()), "assist")
        self.assertEqual(sense.role("M1 vdd fast yf 0 nfet".split()), "assist")
        self.assertEqual(sense.role("M2 vdd fast gt vdd pfet".split()), "precharge")
        self.assertEqual(sense.role("M3 gf gt vdd vdd pfet".split()), "keeper")
        with self.assertRaisesRegex(ValueError, "unexpected dynamic"):
            sense.role("M4 vdd wrong gt vdd pfet".split())


class ClockTest(unittest.TestCase):
    def test_disjoint(self):
        with self.assertRaisesRegex(ValueError, "disjoint"):
            clock.sweep({}, [(0, 0)]*4, [(0, 0)]*4, 1577, [200], None)

    def test_reject_even_if_correct_bits(self):
        row = json.loads((HERE/"route.json").read_text())
        failed = row["train"]["250"]
        self.assertEqual(failed["q_errors"], 0)
        self.assertLess(failed["quality"]["timing"][2], 1.62)
        self.assertLess(failed["energy_pj"], row["train"]["265"]["energy_pj"])
        with self.assertRaisesRegex(ValueError, "no passing pulse"):
            clock.choose({"250": failed})

    def test_fixed_read_transfer(self):
        for case in ("route", "weak"):
            row = json.loads((HERE/f"{case}.json").read_text())
            selected = clock.choose(row["train"])
            self.assertEqual(int(selected), row["selected_ps"])
            self.assertTrue(row["passed"])
            first, trial = row["holdout"]["360"], row["holdout"][selected]
            self.assertLess(trial["energy_pj"], first["energy_pj"])
            self.assertLess(trial["active_pj"], first["active_pj"])
            for candidate in [*row["train"].values(), *row["holdout"].values()]:
                for key in ("read_ps", "graph_sha256", "includes_sha256", "spef_sha256"):
                    self.assertEqual(candidate[key], first[key])
            for high, observation in row["holdout"].items():
                clock.replay(HERE, observation)
                ref = row["train"][high]
                self.assertFalse(set(ref["source"]["words"]) & set(observation["source"]["words"]))
                for measured in (ref, observation):
                    self.assertEqual(measured["verdict"], "pass")
                    self.assertFalse(measured["errors"])
                    self.assertEqual(measured["q_errors"], 0)
                    self.assertGreaterEqual(min(measured["q_margin_ps"]), 20)
                    for rises, expected, peak, reset in measured["quality"].values():
                        self.assertEqual(rises, expected)
                        self.assertGreaterEqual(peak, 1.62)
                        self.assertLess(reset, .18)


class GateTest(unittest.TestCase):
    def test_idle(self):
        from surfing.power_opt import idle

        rows = json.loads((HERE/"idle.json").read_bytes())
        idle.verify(HERE, rows)
        self.assertGreater(rows["dense_gate500"]["useful_pj"], rows["dense_direct"]["useful_pj"])
        self.assertLess(rows["quarter_gate500"]["useful_pj"], rows["quarter_direct"]["useful_pj"]/3)
        self.assertEqual(rows["restart_gate500"]["active_slots"], [1, 2, 4, 5, 9, 10])
        rows["quarter_gate500"]["control"]["pulses"] += 1
        with self.assertRaisesRegex(ValueError, "inconsistent clock"):
            idle.verify(HERE, rows)

    def test_late_enable(self):
        from surfing.power_opt import idle

        rows = json.loads((HERE/"idle.json").read_bytes())
        late = rows["quarter_gate240"]
        self.assertTrue(all(read["bad_bits"] == 0 for read in late["q"]["samples"]))
        late["verdict"] = "pass"
        with self.assertRaisesRegex(ValueError, "late-enable"):
            idle.verify(HERE, rows)

    def test_rejected_dot(self):
        from surfing.power_opt import dot

        row = dot.compare(HERE)
        self.assertEqual(row["verdict"], "fail")
        self.assertEqual(row["errors"]["fast_runt"], 8)
        self.assertIn("fixed_read", row["errors"])
