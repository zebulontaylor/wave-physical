"""Check calibration-only padding and the resulting per-bank data constraints."""

from copy import deepcopy
import os
from pathlib import Path
import unittest

from surfing.single_rail import generic_cost, generic_proof, generic_repair_data as repair
from surfing.single_rail import map as mapper, window_fit
from surfing.single_rail.test_generic_balance import fixture
from surfing.single_rail.test_generic_cost import mapping


def measured(design, pairs, source="fit3"):
    """Supply guarded D bounds and clock offsets in ps for each relay bank."""
    stages = []
    for index, rows in enumerate(pairs):
        names = [c["name"] for c in design["cells"]
                 if c["type"] == mapper.RELAY and c["stage"] == index]
        stages.append(dict(relays=dict(zip(names, rows, strict=True)), advance_ps=50,
                           lead_floor_ps=30, trail_ps=70, fall_ps=100,
                           last_fast_fall_ps=120, last_eval_open_ps=90,
                           fast_opening_ps=80, fast_closing_ps=140,
                           eval_opening_ps=70, eval_closing_ps=130,
                           fast_width_delta_ps=0, eval_width_delta_ps=0,
                           measured_min_e_high_90_ps=40, measured_max_x_ps=280,
                           measured_max_reset_ps=200))
    calibration = dict(source=source, source_leads_ps=[50] * len(stages),
                       source_eval_width_ps=150, step_ps=5, route_sha256={"mapped.v": "parent"},
                       traces={"training": {}, "fresh": {}})
    return window_fit._solve(stages, calibration, None, None, None, 0)


class WindowTest(unittest.TestCase):
    def test_second_bank_charges_previous_recovery(self):
        design = mapping()
        plan = measured(design, [[(500, -80), (430, -200)], [(700, -260), (400, -30)]], "fit2")
        windows = repair._requirements(design, plan, 800)
        first, second = plan["stages"]
        late, early = second["relays"]
        self.assertEqual(windows[late].setup, 1)
        self.assertEqual(windows[early].hold, 701 - 29 + first["recovery_ps"] - 800)
        self.assertGreater(windows[early].hold, 0)
        self.assertTrue(all(windows[n].hold <= 0 for n in first["relays"]))

    def test_foreign_or_incomplete_calibration(self):
        design = mapping(1)
        plan = measured(design, [[(950, -300), (635, -50)]])
        for source, roles in (("seed", ("training", "fresh")), ("fit4", ("training", "fresh")),
                              ("fit1", ("training",)), ("fit2", ("fresh",)),
                              ("fit1", ("training", "fresh", "holdout")),
                              ("fit3", ("training", "fresh", "holdout"))):
            bad = deepcopy(plan)
            bad["calibration"].update(source=source, traces=dict.fromkeys(roles))
            with self.assertRaisesRegex(ValueError, "training and fresh"):
                repair._requirements(design, bad, 850)
        design["sha256"] = {"mapped.v": "other"}
        with self.assertRaisesRegex(ValueError, "different mapping"):
            repair._requirements(design, plan, 850)
        design["sha256"]["mapped.v"] = "parent"
        plan["stages"][0]["relays"].popitem()
        with self.assertRaisesRegex(ValueError, "every relay"):
            repair._requirements(design, plan, 850)

    def test_no_shift_for_a_feasible_target(self):
        design = mapping(1)
        plan = measured(design, [[(950, -300), (635, -50)]])
        self.assertEqual(list(repair.variants(design, liberty=None, rc=None, limits=plan,
                                              target_ps=plan["min_period_ps"])), [])


class ProposalTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.liberty = Path(os.getenv("SKY130HD", generic_cost.route.OPENROAD / "test/sky130hd")) / mapper.TT
        if not cls.liberty.is_file():
            raise unittest.SkipTest("requires the TT Liberty")

    def test_local_buffer_preserves_the_late_path(self):
        design = mapping(1)
        design["sha256"] = {"mapped.v": "parent"}
        plan = measured(design, [[(950, -300), (635, -50)]])
        original, saved = deepcopy(design), deepcopy(plan)
        rc = {net: dict(cap_ff=1.5, max_res_ohm=20) for net in generic_cost.loads(design)}
        options = dict(liberty=self.liberty, rc=rc, limits=plan, target_ps=850)
        proposals = dict(repair.variants(design, **options))
        self.assertEqual(proposals, dict(repair.variants(design, **options)))
        for source in ("fit1", "fit2"):
            earlier = measured(design, [[(950, -300), (635, -50)]], source)
            self.assertEqual(proposals, dict(repair.variants(design, **dict(options, limits=earlier))))
        self.assertEqual((design, plan), (original, saved))
        child = proposals["data_buffer"]
        generic_proof.check(child)
        late, early = plan["stages"][0]["relays"]
        old = {c["name"]: c for c in design["cells"]}
        new = {c["name"]: c for c in child["cells"]}
        self.assertEqual(new[late], old[late])
        added, = new.keys() - old.keys()
        self.assertEqual(new[added]["type"], mapper.BUFFER)
        self.assertEqual(new[added]["pins"], dict(A=old[early]["pins"]["D"], X=new[early]["pins"]["D"]))
        for word in range(4):
            self.assertEqual(mapper.evaluate(child, word), mapper.evaluate(design, word))
        self.assertEqual(list(repair.variants(design, **options, area_limit=1)), [])

    def test_same_pin_late_and_early_only_permits_an_internal_branch(self):
        design = fixture(1, bypass=False)
        plan = measured(design, [[(900, -60)]])
        rc = {net: dict(cap_ff=1.5, max_res_ohm=20) for net in generic_cost.loads(design)}
        proposals = dict(repair.variants(design, liberty=self.liberty, rc=rc,
                                         limits=plan, target_ps=770))
        self.assertEqual(list(proposals), ["data_branch"])
        child = proposals["data_branch"]
        generic_proof.check(child)
        relay, = (c for c in design["cells"] if c["type"] == mapper.RELAY)
        self.assertIn(relay, child["cells"])
        for word in range(8):
            self.assertEqual(mapper.evaluate(child, word), mapper.evaluate(design, word))


if __name__ == "__main__":
    unittest.main()
