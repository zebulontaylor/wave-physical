"""Check single-rail selection, charge accounting and proof boundaries."""

from copy import deepcopy
import os
from pathlib import Path
import shutil
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.single_rail import closure, map as mapper, moves, optimize, pulse_schedule, route
from surfing.wires.report import digest


LIB = Path(os.getenv("SKY130HD", route.OPENROAD / "test/sky130hd")) / mapper.TT
TOOLS = LIB.is_file() and all(shutil.which(cmd) for cmd in ("sta", "yosys", "yosys-abc"))


class SearchTest(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.out = Path(work.name) / "out"

    def test_target_and_three_metric_frontier(self):
        rows = [dict(variant=name, mapped_sha256=name, min_period_ps=t,
                     energy_proxy_ff=charged, area_um2=area)
                for name, t, charged, area in (("fast", 940, 150, 2010), ("best", 1000, 100, 2010),
                                               ("worse", 1100, 105, 2010), ("small", 1100, 110, 1910))]
        self.assertEqual(min(rows, key=optimize.key)["variant"], "best")
        self.assertEqual(min(rows, key=lambda row: optimize.key(row, 900))["variant"], "fast")
        self.assertEqual(optimize.frontier(rows), ["fast", "best", "small"])

    def test_archived_search_and_route(self):
        folder = optimize.P24.parent / "estimates"
        summary = optimize.read(folder / "joint.json")
        self.assertEqual(digest(optimize.P24), summary["source_archive_sha256"])
        self.assertEqual(digest(optimize.TRAIN), summary["training_sha256"])
        self.assertEqual(digest(mapper.RTL), summary["rtl_sha256"])
        for report in (summary["search"], summary["physical"]):
            ranked = sorted(report["variants"], key=lambda row: optimize.key(row, summary["target_ps"]))
            self.assertEqual(ranked, report["variants"])
            self.assertEqual(report["best"], ranked[0]["variant"])
            self.assertEqual(report["selected"], [r["variant"] for r in ranked[:report["beam"]]])
            self.assertTrue(all(r["area_um2"] <= summary["area_limit_um2"] for r in ranked))
            self.assertTrue(all(r["proved"] for r in ranked[:report["beam"]]))
        archive = folder / summary["archive"]
        self.assertEqual(digest(archive), summary["archive_sha256"])
        with tarfile.open(archive) as bundle:
            bundle.extractall(self.out, filter="data")
        route_data = closure._audit(self.out, summary["platform_sha256"])
        winner = summary["physical"]["variants"][0]
        self.assertEqual(winner["mapped_sha256"], route_data["sha256"]["mapped.v"])
        self.assertEqual(winner["spef_sha256"], route_data["sha256"]["design.spef"])
        self.assertEqual(winner["area_um2"], route_data["cell_area_um2"])
        schedule = optimize.read(self.out / "schedule.json")
        self.assertEqual(winner["min_period_ps"], schedule["min_period_ps"])
        optimize._check_timing(schedule, optimize._validate_controls(optimize.read(self.out / "design.json")))
        trial = summary["training"]["best_e155"]
        self.assertEqual(trial["spef_sha256"], winner["spef_sha256"])
        self.assertEqual(trial["period_ps"], winner["min_period_ps"])
        self.assertEqual(trial["expected_words"], trial["observed_words"])
        self.assertEqual((trial["verdict"], trial["errors"]), ("fail", {"e": 16}))
        self.assertLess(trial["min_e_high_50_ps"]["value"], schedule["stages"][0]["min_eval_ps"])
        self.assertNotIn("training_only_projection", trial)
        wider = summary["training"]["best_e180"]
        self.assertEqual(wider["spef_sha256"], winner["spef_sha256"])
        self.assertEqual((wider["verdict"], wider["errors"]), ("fail", {"window": 112}))
        overlap = wider["nominal_reset_overlap_ps"]
        self.assertEqual(overlap["count"], winner["relays"][0] * (wider["launches"] - 1))
        self.assertGreater(overlap["minimum"], 0)
        self.assertGreater(wider["training_only_projection"]["min_period_ps"],
                           summary["training"]["p24"]["projection_at_180_ps_e"]["min_period_ps"])

    def test_cyclic_charging_and_negative_pulses(self):
        design = dict(inputs=["a"], outputs=["y"], phases=["f0", "f1"], evaluates=["e0", "e1"],
                      cells=[dict(name="c", type=mapper.BUFFER, stage=0, pins=dict(A="e0", X="e")),
                             dict(name="r", type=mapper.RELAY, stage=0,
                                  pins=dict(D="a", E="e", FAST="f0", X="q")),
                             dict(name="i", type="inv_1", stage=1, pins=dict(A="q", Y="n")),
                             dict(name="o", type=mapper.RELAY, stage=1,
                                  pins=dict(D="n", E="e1", FAST="f1", X="y"))])
        caps = {mapper.BUFFER: dict(A=0), mapper.RELAY: dict(E=0, D=0, FAST=0), "inv_1": dict(A=0)}
        rc = {net: dict(cap_ff=1) for net in mapper.evaluate(design, 0, nets=True)}
        # The four roots and their buffer switch every launch. Two consecutive
        # ones each charge q and recharge n, which returns high on reset.
        self.assertEqual(optimize.charged_ff(design, caps, rc, [1, 1]), 7)
        # One input rise and a 7 fF output pulse in two launches.
        self.assertEqual(optimize.charged_ff(design, caps, rc, [0, 1]), 10)
        rc.pop("a")
        with self.assertRaisesRegex(ValueError, "wire loads"):
            optimize.charged_ff(design, caps, rc, [1])

    def test_bank_check_rejects_a_control_swap_and_data_bypass(self):
        optimize.seed(self.out)
        self.assertFalse((self.out / "route").exists())
        design = optimize.read(self.out / "design.json")
        self.assertEqual([len(names) for names in optimize._validate_controls(design)], [15, 10])
        relay = next(c for c in design["cells"] if c["type"] == mapper.RELAY and c["stage"] == 1)
        old = relay["pins"].copy()
        relay["pins"]["FAST"] = design["phases"][0]
        with self.assertRaisesRegex(ValueError, "wrong pulse wiring"):
            optimize._validate_controls(design)
        relay["pins"] = dict(old, D="a0")
        with self.assertRaisesRegex(ValueError, "wrong data stage"):
            optimize._validate_controls(design)
        with self.assertRaises(FileExistsError):
            optimize.seed(self.out)

    def test_each_guarded_check_is_required(self):
        row = dict(name="l", slack_ps=dict(setup=4, hold=0, recovery=1, lead=4, tail=5,
                                           eval_high=1, eval_low=1, fast_high=1))
        second = dict(name="r", slack_ps=dict(row["slack_ps"], clear=0))
        schedule = dict(stages=[dict(relays=[row]), dict(relays=[second])],
                        min_period_ps=1700, period_ps=1700)
        banks = [{"l"}, {"r"}]
        optimize._check_timing(schedule, banks)
        self.assertEqual(optimize._critical(schedule)[1]["checks"], ["clear", "hold"])
        for slack in ({"clear": -1}, {"hold": float("nan")}):
            bad = deepcopy(schedule)
            bad["stages"][1]["relays"][0]["slack_ps"].update(slack)
            with self.assertRaisesRegex(ValueError, "invalid slack"):
                optimize._check_timing(bad, banks)
        second["slack_ps"].pop("clear")
        with self.assertRaisesRegex(ValueError, "invalid slack"):
            optimize._check_timing(schedule, banks)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            optimize._check_timing(schedule, [{"l", "missing"}, {"r"}])

    def test_budget_rejections_and_proof_errors(self):
        liberty = self.out.parent / mapper.TT
        liberty.write_text("test library")
        for limits, reason in ((dict(area_limit=50), "area limit"),
                               (dict(energy_limit_ff=50), "charged load limit")):
            with (patch.object(optimize.subprocess, "check_output", return_value="test"),
                  patch.object(moves, "prove"), patch.object(optimize, "score",
                  return_value=dict(area_um2=100, energy_proxy_ff=100, min_period_ps=1000))):
                result = optimize.search(self.out / reason, liberty, rounds=0, **limits)
                self.assertEqual(result["selected"], [])
                self.assertEqual(result["rejected"][0]["reason"], reason)
        with (patch.object(optimize.subprocess, "check_output", return_value="test"),
              patch.object(moves, "prove", side_effect=ValueError("proof failed")),
              self.assertRaisesRegex(ValueError, "proof failed")):
            optimize.search(self.out / "invalid", liberty)
        with self.assertRaisesRegex(ValueError, "positive"):
            optimize.search(self.out, LIB, area_limit=float("nan"))

    def test_infeasible_candidate_does_not_hide_a_valid_seed(self):
        liberty = self.out.parent / mapper.TT
        liberty.write_text("test library")
        scored = dict(variant="p24", mapped_sha256="seed", area_um2=100,
                      min_period_ps=1000, energy_proxy_ff=100)
        bad = pulse_schedule.Infeasible("narrow E")

        def edit(parent, folder, liberty, move):
            folder.mkdir()
            (folder / "mapped.v").write_text("edited")

        with (patch.object(optimize.subprocess, "check_output", return_value="test"),
              patch.object(moves, "prove"), patch.object(optimize, "read", return_value={}),
              patch.object(optimize, "propose", return_value=[dict(kind="pulse")]),
              patch.object(optimize, "apply", side_effect=edit),
              patch.object(optimize, "score", side_effect=[scored, bad])):
            result = optimize.search(self.out, liberty, rounds=1)
        self.assertEqual(result["selected"], ["p24"])
        self.assertEqual(result["rejected"][0]["reason"], "narrow E")

    def test_physical_loop_uses_shortlist_and_limits(self):
        selected = dict(selected=["winner"], variants=[])
        with (patch.object(optimize, "search", return_value=selected),
              patch.object(closure, "optimize", return_value=selected) as run,
              patch("builtins.print")):
            result = optimize.main([str(self.out), "--route-rounds", "1", "--route-budget", "3",
                                    "--wave-route", "--area-limit", "2300", "--energy-limit-ff", "990"])
        self.assertEqual(result, 0)
        self.assertEqual(run.call_args.args[:2], ([self.out / "winner"], self.out / "physical"))
        self.assertEqual(run.call_args.kwargs["area_limit"], 2300)
        self.assertEqual(run.call_args.kwargs["energy_limit_ff"], 990)
        self.assertTrue(run.call_args.kwargs["wave_route"])
        self.assertEqual(run.call_args.kwargs["route_budget"], 3)

    @unittest.skipUnless(TOOLS, "needs SKY130HD, OpenSTA, Yosys and ABC")
    def test_one_round_and_stale_mapping(self):
        result = optimize.search(self.out, LIB, rounds=1, beam=1, moves_per_parent=2)
        self.assertEqual(result, optimize.read(self.out / "search.json"))
        self.assertEqual(len(result["variants"]) + len(result["rejected"]), 3)
        self.assertTrue(result["selected"])
        for row in result["variants"]:
            if row["variant"] in result["selected"] + result["pareto"]:
                self.assertTrue(row["proved"])
                candidate = self.out / row["variant"]
                self.assertIn("Networks are equivalent", (candidate / "cec.log").read_text())
                schedule = optimize.read(candidate / "schedule.json")
                self.assertFalse(schedule["transient_verified"])
                self.assertEqual(row["mapped_sha256"], schedule["mapped_sha256"])
                self.assertTrue(row["critical"])
        seed = self.out / "p24"
        stale = dict(optimize.read(seed / "schedule.json"), mapped_sha256="old")
        with self.assertRaisesRegex(ValueError, "different mapping"):
            optimize.propose(seed, stale, LIB, 1)
        with (seed / "mapped.v").open("a") as output:
            output.write("\n")
        with self.assertRaisesRegex(ValueError, "hash mismatch"):
            optimize.score(seed, LIB)


if __name__ == "__main__":
    unittest.main()
