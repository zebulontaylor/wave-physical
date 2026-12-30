"""Check corner schedules, source uncertainty and fixed reads without EDA tools."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.single_rail import check, corners, stress


def fixture(name="tt", width=200):
    relay = dict(name="l0", first_ps=180, settled_ps=530,
                 reset_first_ps=180, reset_settled_ps=530,
                 rise_late_ps=130, fall_early_ps=125, eval_early_ps=110,
                 eval_late_ps=115, eval_fall_early_ps=110, eval_fall_late_ps=115,
                 eval_opening_ps=80, eval_closing_ps=150, fast_opening_ps=90,
                 fast_closing_ps=160, x_late_ps=300, reset_late_ps=280)
    bank = dict(x_late_ps=300, reset_late_ps=280, relays=[relay])
    return dict(name=name, min_eval_ps=width, banks=[bank])


class TestCorners(unittest.TestCase):
    def test_scale_preserves_ports_and_scales_coupling(self):
        original = """*C_UNIT 1 PF
*R_UNIT 1 OHM
*D_NET *1 0.012
*CONN
*I *2:A I *D cell
*CAP
1 *2:A 0.009
2 *2:A *3:B 0.003
*RES
1 *2:A *1:1 25
*END
"""
        text = corners.scale_spef(original, 1.2)
        self.assertEqual(text, original.replace("0.012", "0.0144").replace(
            "0.009", "0.0108").replace("0.003", "0.0036").replace("25", "30"))
        with self.assertRaises(ValueError):
            corners.scale_spef(original, 0)

    def test_probe_proxy_scales_evaluation_and_reset_independently(self):
        probe = corners.read(corners.PROBE)
        params, width = corners.proxy(probe, (100, 100), (50, 200))
        self.assertEqual(width, 100)
        self.assertEqual(params["x_late_ps"], 123)
        self.assertEqual(params["reset_late_ps"], 335)
        self.assertEqual(params["slew_ps"], 136)

    def test_common_schedule_uses_other_corners_hold(self):
        # A slow setup and fast hold can make the shared period longer
        # than either one-corner period.
        slow = fixture("ss")
        slow["banks"][0]["relays"][0].update(settled_ps=920, reset_first_ps=530)
        fast = fixture("ff")
        fast["banks"][0]["relays"][0].update(settled_ps=440, reset_first_ps=90)
        individual = [corners.retime([case], 30, 0, 0) for case in (slow, fast)]
        common = corners.retime([fast, slow], 30, 0, 0)
        self.assertGreater(common["period_ps"], max(s["period_ps"] for s in individual))
        self.assertEqual(common["limiting_checks"]["setup"]["case"], "ss")
        self.assertEqual(common["limiting_checks"]["hold"]["case"], "ff")
        self.assertEqual(common["period_ps"], (920 + 30 - 80) + (205 + 150 + 30 - 90))
        self.assertTrue(all(row["failures"] == 0 for row in common["limiting_checks"].values()))

    def test_jitter_and_variation_charge_both_edges(self):
        case = fixture()
        nominal = corners.constraints(case["banks"], "tt", 30, 205, 0, 0)
        stressed = corners.constraints(case["banks"], "tt", 30, 205, 10, .05)
        setup = next(c for c in nominal if c.check == "setup")
        varied = next(c for c in stressed if c.check == "setup")
        self.assertEqual(setup.delay_ps, 530 + 30 - 80)
        self.assertEqual(varied.delay_ps, 557 + 30 - 76 + 20)
        self.assertGreater(corners.retime([case], 30, 10, .05)["period_ps"],
                           corners.retime([case], 30, 0, 0)["period_ps"])

    def test_leaf_width_loss_is_independent_of_period(self):
        case = fixture()
        nominal = corners.retime([case], 30, 0, 0)
        self.assertTrue(nominal["passes_width_policy"])
        case["banks"][0]["relays"][0]["fall_early_ps"] = 90
        narrowed = corners.retime([case], 30, 0, 0)
        self.assertFalse(narrowed["passes_width_policy"])
        self.assertEqual(narrowed["width_policy"]["fast_width"]["worst_ps"], -20)

    def test_shared_deadline_and_aperture(self):
        case = fixture()
        schedule = dict(period_ps=1000, guard_ps=30, eval_width_ps=200,
                        eval_ps=[535], phases_ps=[450], widths_ps=[650],
                        stages=[dict(x_late_ps=450, reset_late_ps=300,
                                     min_eval_ps=180, min_leaf_ps=630)])
        fixed = corners.fixed(case, schedule, 900, 0, 0)
        self.assertEqual(fixed["checks"]["read_setup"]["worst_ps"], -135)
        self.assertEqual(fixed["checks"]["proxy_aperture"]["worst_ps"], -5)
        self.assertEqual(fixed["checks"]["eval_width"]["worst_ps"], 15)
        self.assertFalse(fixed["passes"])
        late_read = corners.fixed(case, schedule, 1040, 0, 0)
        self.assertTrue(late_read["passes_calibrated_width"])
        self.assertFalse(late_read["passes"])
        narrow = corners.fixed(case, schedule, 1040, 10, 0)
        self.assertLess(narrow["checks"]["eval_width"]["worst_ps"], 0)

    def test_previous_reset_and_next_launch_use_different_edges(self):
        case = fixture()
        stage = fixture()["banks"][0]
        stage["relays"][0].update(name="l1", reset_first_ps=75, reset_settled_ps=300)
        case["banks"].append(stage)
        edges = corners.constraints(case["banks"], "tt", 30, 205, 0, 0)
        hold, = [edge for edge in edges if edge.relay == "l1" and edge.check == "hold"]
        clear, = [edge for edge in edges if edge.relay == "l1" and edge.check == "clear"]
        self.assertEqual((hold.source, hold.target, hold.periods), ("E1", "Z0", 0))
        self.assertEqual((clear.source, clear.target, clear.periods), ("Z0", "E1", 1))
        self.assertEqual(hold.delay_ps, 205 + 150 + 30 - 75)
        self.assertEqual(clear.delay_ps, 300 + 30 - 80)

    def test_fixed_transient_keeps_all_corners_after_a_failure(self):
        with TemporaryDirectory() as tmp, patch("surfing.single_rail.stress.run") as run:
            path = Path(tmp)
            (path / "design.json").write_text(json.dumps(dict(inputs=list(range(32)))))
            run.side_effect = [dict(verdict="fail", errors={"d": 1}),
                               dict(verdict="pass", errors={})]
            schedule = {"period_ps": 1270}
            reports = corners.transients(path, path, schedule, 2930, ["ff", "ss"], [0, 1],
                                         5, True)
            self.assertEqual(reports["corners"]["ff"]["verdict"], "fail")
            self.assertEqual(reports["corners"]["ss"]["verdict"], "pass")
            self.assertEqual(run.call_count, 2)
            for call, name in zip(run.call_args_list, ("ff", "ss"), strict=True):
                self.assertEqual(call.args, (path, path / name, schedule, 2930, [0, 1]))
                self.assertEqual(call.kwargs, dict(corner=name, step_ps=5, measure_only=True))

    def test_saved_corner_failures(self):
        evidence = Path(__file__).with_name("evidence")
        record = corners.read(evidence / "estimates/corners.json")
        trial = corners.read(evidence / "near_ns/p1258e140.json")
        self.assertEqual(record["route_sha256"], trial["route"]["sha256"])
        self.assertEqual(record["fixed_schedule"], trial["schedule"])
        self.assertEqual(record["fixed_read_ps"], trial["read_ps"])
        self.assertEqual(record["words"], list(stress.DIRECTED[:4]))
        self.assertEqual(record["probe_sha256"], corners.digest(corners.PROBE))
        expected = [check.dot4(word) for word in record["words"]]
        for name, report in record["measurements"].items():
            self.assertEqual(report["expected_words"], expected)
            self.assertEqual(report["read_ps"], record["fixed_read_ps"])
            self.assertEqual(report["corner"], name)
        tt, ff, ss = (record["measurements"][name] for name in ("tt", "ff", "ss"))
        self.assertEqual(tt["verdict"], "pass")
        self.assertEqual(ff["observed_words"], expected)
        self.assertEqual(ff["verdict"], "fail")
        self.assertEqual([row["hold_ps"] for row in ff["d_failures"]], [29.001, -13.175])
        self.assertEqual(ss["observed_words"], [0] * len(expected))
        self.assertEqual(ss["verdict"], "fail")
        for bank in ss["leaf_crossings"]:
            self.assertEqual(bank["e"]["max_rises"], [0, 0, 0])
            self.assertLess(bank["e"]["peak_v"], .1 * ss["supply_v"])
        self.assertFalse(record["common_all_rc"]["passes_width_policy"])
        self.assertGreater(record["common_nominal_rc"]["period_ps"],
                           max(c["rc"]["1"]["retimed"]["period_ps"]
                               for c in record["corners"].values()))

    def test_p30_fixed_read_and_window_failures(self):
        evidence = Path(__file__).with_name("evidence")
        record = corners.read(evidence / "estimates/corners_p30.json")
        trial = corners.read(evidence / "near_ns/short1220e116.json")
        self.assertEqual(record["route_sha256"], trial["route"]["sha256"])
        self.assertEqual(record["fixed_schedule"], trial["schedule"])
        self.assertEqual(record["fixed_read_ps"], trial["read_ps"])
        self.assertEqual(record["words"], list(stress.DIRECTED[:4]))
        expected = [check.dot4(word) for word in record["words"]]
        tt, ff, ss = (record["measurements"][name] for name in ("tt", "ff", "ss"))
        for report in (tt, ff, ss):
            self.assertEqual(report["expected_words"], expected)
            self.assertEqual(report["read_ps"], trial["read_ps"])
        self.assertEqual(tt["verdict"], "pass")
        self.assertEqual(ff["observed_words"], expected)
        self.assertEqual(ff["errors"], {"d": 5, "window": 45})
        self.assertEqual(ff["d_limits"][0]["hold"]["hold_ps"], -22.856)
        self.assertEqual(ss["observed_words"], [0] * len(expected))
        self.assertTrue(all(bank["e"]["max_rises"] == [0, 0, 0] for bank in ss["leaf_crossings"]))
        self.assertEqual(ss["errors"], {"fast": 25, "e": 25, "read": 1, "output": 4})
        self.assertFalse(record["common_nominal_rc"]["passes_width_policy"])


if __name__ == "__main__":
    unittest.main()
