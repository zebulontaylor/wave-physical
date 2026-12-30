"""Exercise extracted-control replay and atomic complementary-rail replacement."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.compile_route import feedback, feedback_bursts, guide_report, guides
from surfing.compile_route.test_guides import seed


class Feedback(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.routes = seed(self.root)
        # The rails take identical detours. Moving just one exposes a load imbalance.
        indirect = [(1000,1000,2000,6000,2), (1000,5000,6000,6000,3), (5000,1000,6000,6000,2)]
        self.routes["low"] = self.routes["high"] = indirect
        (self.root/"route.guide").write_text(guides.grid.serialize(self.routes))
        self.layout = guides.Placement(self.root)
        self.pitch, self.free = guides.grid.capacity((self.root/"capacity.tsv").read_text())
        self.macros = dict(re.findall(r"^MACRO (\w+)\s+(.*?)^END \1$",
                                      (self.root/"cells.lef").read_text(), re.S|re.M))
        self.model = json.loads(guides.guide.DEFAULT.read_text())
        self.cap = dict(high=4, low=4, pulse=10)

    def repair(self):
        return feedback.repair(self.layout, self.routes, self.pitch, self.free,
                               guides.grid.die_size(self.root), self.macros, self.model, self.cap)

    def test_joint_plan_reserves_both_tracks(self):
        before = self.free.copy()
        result, stats = self.repair()
        self.assertEqual(stats["examined"], [["high","low"]])
        self.assertEqual(set(stats["changed"]), {"high","low"})
        for name, change in stats["changed"].items():
            self.assertEqual((change["before"]["steps"],change["after"]["steps"]), (12,4))
            self.assertEqual(change["extracted_control_ff"], self.cap[name])
        self.assertEqual(result["high"], result["low"])
        self.assertEqual(result["pulse"], self.routes["pulse"])
        self.assertEqual(self.free[1,1,3], before[1,1,3]-2)
        self.assertEqual(self.free[1,5,3], before[1,5,3]+2)

    def test_one_spare_track_cannot_serve_both_rails(self):
        for edge in self.free:
            self.free[edge] = int(edge[1:] == (1,3))
        rows, peers = guides.classes(self.layout.graph)
        choices, _ = feedback.candidates(self.layout, rows, peers, self.routes, self.pitch,
                                         guides.grid.die_size(self.root), self.macros, self.cap)
        _, group, plans = choices[0]
        original = self.free.copy()

        def estimate(name, rects):
            return guides.measure(self.layout, rows[name], rects, self.pitch, self.model,
                                  guides.grid.die_size(self.root))

        edited = feedback.joint(group, plans, self.routes, self.free, self.pitch,
                                guides.grid.die_size(self.root), self.cap, estimate)
        self.assertIsNone(edited)
        self.assertEqual(original, self.free)

    def test_leaf_fallback_and_missing_data(self):
        self.cap.update(high=1, low=1)
        result, stats = self.repair()
        self.assertEqual(list(stats["changed"]), ["pulse"])
        self.assertEqual(result["high"], self.routes["high"])
        del self.cap["high"]
        with self.assertRaisesRegex(ValueError,"inventory"):
            self.repair()

    def test_separate_net_and_pair_detection(self):
        rows, peers = guides.classes(self.layout.graph)
        before = {k:dict(cap_ff=v) for k,v in self.cap.items()}
        after = dict(before, high=dict(cap_ff=2), pulse=dict(cap_ff=13))
        changes = {"high":dict(before=before["high"], after=after["high"])}
        result = guide_report.impact(rows, peers, before, after, changes)
        self.assertEqual(result["edited_delta_ff"], -2)
        self.assertEqual(result["unedited_delta_ff"], 3)
        self.assertEqual(result["largest_unedited_increases"][0]["net"], "pulse")
        self.assertEqual(result["largest_pair_increases"][0]["imbalance_ff"], [0,2])

    def test_full_width_carry_pairs(self):
        for bits in (4,8,16):
            rows = list(feedback_bursts.carries(bits, 8, 5))
            mask = (1 << bits)-1
            self.assertEqual(len(set(rows)), 16)
            for i in range(0,16,2):
                (first,no_carry), (second,carry) = rows[i:i+2]
                self.assertEqual(first & 1, 1)
                self.assertEqual((first >> bits) ^ (first & mask), mask)
                self.assertEqual(second-first, 1 << bits)
                self.assertEqual((no_carry, carry), (mask,mask+1))

    def test_snapshot_survives_control_removal_and_rejects_new_layout(self):
        for name in feedback.MATCH:
            if not (self.root/name).exists():
                (self.root/name).write_text("same")
        with TemporaryDirectory() as folder:
            control = Path(folder)
            for name in feedback.MATCH:
                shutil.copyfile(self.root/name, control/name)
            results = (dict(sha256={"rc.json":"rc", "routed.spef":"spef"}),
                       {k:dict(cap_ff=v) for k,v in self.cap.items()})
            with patch.object(guide_report,"results",return_value=results):
                feedback.install(self.root, "report_wire_length -global_route -summary\n", control=control)
        hook = (self.root/"guides.tcl").read_text()
        self.assertEqual(hook.count("-B feedback.py "), 2)
        env = dict(os.environ, PYTHONHASHSEED="98", PYTHONPATH=str(Path(__file__).resolve().parents[2]))
        subprocess.run([sys.executable,"-B",self.root/"feedback.py",self.root],
                       cwd=self.root.parent, env=env, check=True, capture_output=True)
        shutil.copyfile(self.root/"repaired.guide",self.root/"imported.guide")
        self.assertEqual(feedback.verify(self.root)["groups"], 1)
        (self.root/"placed.def").write_text("changed")
        with self.assertRaisesRegex(ValueError,"placed.def"):
            feedback.verify(self.root)


class FeedbackEvidence(unittest.TestCase):
    folder = Path(__file__).resolve().parent/"evidence"/"guides"

    def read(self, stem):
        return json.loads((self.folder/f"{stem}.json").read_text())

    def comparison(self, name):
        case = self.read(f"{name}_feedback")
        self.assertEqual(case["policy_sha256"], guides.digest(Path(feedback.__file__)))
        self.assertEqual(case["screen"], guide_report.screen(case["control"], case["guided"]))
        self.assertLessEqual(case["groups"], case["group_budget"])
        self.assertLessEqual(case["examined"], feedback.SEARCHES)
        impact = case["impact"]
        measured = sum(v["extracted"][1]["cap_ff"]-v["extracted"][0]["cap_ff"]
                       for v in case["edited"].values())
        self.assertAlmostEqual(measured, impact["edited_delta_ff"], places=5)
        delta = case["guided"]["wire_end_total_ff"]-case["control"]["wire_end_total_ff"]
        self.assertAlmostEqual(measured+impact["unedited_delta_ff"], delta, places=5)
        for row in impact["largest_unedited_increases"]:
            self.assertNotIn(row["net"], case["edited"])
            self.assertGreater(row["delta_ff"], 0)
        for row in case["edited"].values():
            p = row["prediction"]
            self.assertEqual(p["extracted_control_ff"], row["extracted"][0]["cap_ff"])
            self.assertLessEqual(p["after"]["steps"]+2, p["before"]["steps"])
            self.assertLessEqual(p["after"]["cap_ff"]+1,
                                 min(p["extracted_control_ff"], p["before"]["cap_ff"]))
        return case

    def matched(self, case, original, updated):
        ref, new = json.loads(original.read_text()), self.read(updated)
        for key in ("name", "graph_sha256", "corner", "source", "expected", "includes_sha256",
                    "supply_v", "temperature_c", "step_ps", "data_offset_ps", "cells", "ngspice"):
            self.assertEqual(ref[key], new[key], key)
        self.assertEqual(ref["annotation"]["ideal_deck_sha256"], new["annotation"]["ideal_deck_sha256"])
        for key, result in (("control",ref), ("guided",new)):
            self.assertEqual(case[key]["router_violations"], 0)
            self.assertTrue(result["annotation"]["coupled"])
            self.assertEqual(result["annotation"]["spef_sha256"], case[key]["spef_sha256"])
            self.assertEqual(result["annotation"]["graph_sha256"], case["common_sha256"]["graph.json"])
            self.assertEqual(result["q"]["guard_ps"], 20)
        if ref["q"]["fixed"]:
            self.assertTrue(new["q"]["fixed"])
            self.assertEqual(new["read_ps"], ref["read_ps"])
        return ref, new

    def test_adder_feedback(self):
        case = self.comparison("add8")
        self.assertEqual(case["screen"]["preferred"], "control")
        self.assertIn("data.cap_ff", case["screen"]["improved"])
        self.assertIn("leaf.cap_ff", case["screen"]["worse"])
        self.assertEqual(set(case["edited"]), {"n67","t67","n122"})
        ref, new = self.matched(case, self.folder.parents[2]/"compile/evidence/routed/add8_wave_tt_holdout.json",
                                "add8_feedback_holdout")
        self.assertEqual(new["verdict"], "pass")
        self.assertGreater(new["inputs_at_half_supply"]["gap"]["ps"],
                           ref["inputs_at_half_supply"]["gap"]["ps"])
        self.assertLess(new["energy_pj"], ref["energy_pj"])
        original = self.folder.parents[2]/"compile/evidence/automatic/add8_wave_tt/holdout.json"
        old, new = self.matched(case, original, "add8_feedback_680_holdout")
        self.assertEqual(old["source"]["words"], self.read("add8_feedback_640_holdout")["source"]["words"])
        self.assertEqual((old["verdict"], new["verdict"]), ("pass","pass"))
        self.assertEqual(new["read_ps"], 1615)
        self.assertLess(new["data_extrema"]["highest_trough"]["v"],
                        old["data_extrema"]["highest_trough"]["v"])

    def test_one_reset_recovers_while_another_still_fails(self):
        case = self.comparison("add8")
        original = self.folder.parents[2]/"compile/evidence/automatic/add8_wave_tt"
        for stage, base in (("training",original/"training_640_320_70.json"),
                            ("holdout",self.folder/"add8_control_640_holdout.json")):
            ref, new = self.matched(case, base, f"add8_feedback_640_{stage}")
            both = self.read(f"add8_{stage}_recovery")
            self.assertEqual((ref["verdict"], new["verdict"]),
                             ("fail","pass" if stage == "training" else "fail"))
            for side, run in (("control",ref), ("guided",new)):
                sample = both[side]
                for name in ("samples_sha256", "deck_sha256", "verdict", "errors"):
                    self.assertEqual(sample[name],run[name])
                self.assertEqual(sample["worst"],run["data_extrema"]["highest_trough"])
                self.assertAlmostEqual(sample["pj_per_launch"],run["energy_pj"]/6,places=5)
                self.assertTrue(all(not s["bad_bits"] for s in run["q"]["samples"]))
                for record in sample["recovery"]:
                    self.assertEqual(len(record["transitions"]),5)
                    self.assertEqual(record["worst_v"],max(t["joint_low_v"] for t in record["transitions"]))
                    for t in record["transitions"]:
                        self.assertEqual(t["joint_low_v"],max(t["pin_v"]))
                        self.assertEqual(t["samples_below_limit"] > 0, t["joint_low_v"] < .18)
                local = {r["pins"][0]:r["worst_v"] for r in sample["recovery"]}
                self.assertEqual(local["pin_xg90_at"] < .18, side == "guided")
                if stage == "holdout":
                    self.assertGreater(local["pin_xg151_bt"],.18)

    def test_independent_adder_words(self):
        case = self.comparison("add8")
        old, new = self.matched(case, self.folder/"add8_control_seed4.json","add8_feedback_seed4")
        self.assertEqual((old["verdict"], new["verdict"]), ("pass","pass"))
        self.assertEqual((new["source"]["period_ps"],new["read_ps"]), (680,1615))
        self.assertGreater(new["inputs_at_half_supply"]["gap"]["ps"],
                           old["inputs_at_half_supply"]["gap"]["ps"])
        self.assertLess(new["energy_pj"],old["energy_pj"])
        original = self.folder.parents[2]/"compile/evidence/routed/add8_wave_tt.json"
        used = set(json.loads(original.read_text())["source"]["words"])
        for key in ("holdout", "640_training", "640_holdout"):
            used.update(self.read("add8_feedback_"+key)["source"]["words"])
        fresh = new["source"]["words"]
        self.assertEqual(len(set(fresh)),6)
        self.assertFalse(used.intersection(fresh))
        used.update(fresh)
        carries = list(feedback_bursts.carries(8,8,7))
        self.assertFalse(used.intersection(w for w,_ in carries))
        original, revised = self.matched(case, self.folder/"add8_control_carry.json","add8_feedback_carry")
        self.assertEqual(list(zip(original["source"]["words"], original["expected"])), carries)
        self.assertEqual(original["coverage"]["q_bits"], 144)
        self.assertEqual((original["verdict"], revised["verdict"]), ("pass","pass"))
        self.assertEqual((revised["source"]["period_ps"],revised["read_ps"]), (680,1615))
        self.assertLess(revised["energy_pj"],original["energy_pj"])
        self.assertLess(revised["data_extrema"]["highest_trough"]["v"],
                        original["data_extrema"]["highest_trough"]["v"])

    def test_reserved_circuits_decline_infeasible_shortcuts(self):
        root = self.folder.parents[4]/"wave-lab/reports/surfing/scale/evidence"
        for name, examined, read in (("swap3",4,1260), ("delta5x3",6,1450)):
            with self.subTest(name=name):
                case = self.comparison(name)
                self.assertEqual(case["examined"],examined)
                self.assertFalse(case["edited"])
                self.assertTrue(case["same_routed_def"])
                self.assertTrue(case["same_spef_ignoring_date"])
                self.assertEqual(case["control"]["rc_sha256"],case["guided"]["rc_sha256"])
                old, new = self.matched(case, root/name/"holdout.json",name+"_feedback_holdout")
                self.assertEqual(new["verdict"], "pass")
                self.assertEqual((new["read_ps"],new["coverage"]["q_bits"]), (read,36))
                for key in ("deck_sha256","samples_sha256","energy_pj","data_extrema","common_q_bands_ps"):
                    self.assertEqual(old[key],new[key])


if __name__ == "__main__":
    unittest.main()
