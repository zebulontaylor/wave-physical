"""Check useful skew and pulse-tree invariants without running a physical flow."""

from collections import Counter
from copy import deepcopy
import unittest

from surfing.single_rail import map as mapper, pulse_groups, pulse_schedule


def fixture(dots=("",), *, skew_fast=False):
    cells = []
    rows = []
    for prefix in dots:
        for root, net in (("phase0", "f"), ("eval0", "e")):
            for i in range(2):
                leaf = prefix + net + str(i)
                input_net = prefix + net + "0" if i else root
                cells.append(dict(name=leaf + "_buf", type=mapper.BUFFER, stage=0,
                                  pins=dict(A=input_net, X=leaf)))
        for i in range(4):
            name = prefix + f"l0_{i}"
            enable = i // 2
            fast = int(i in (0, 3)) if skew_fast else enable
            pins = dict(D="a", X=name + "_x", E=prefix + f"e{enable}", FAST=prefix + f"f{fast}")
            cells.append(dict(name=name, stage=0, type=mapper.RELAY, pins=pins))
            e, f = 100 + 80 * enable, 100 + 80 * fast
            first = 150 if i == 2 else 350
            settled = 1000 if i == 0 else 800
            rows.append(dict(name=name, first_ps=first, settled_ps=settled,
                             reset_first_ps=first, reset_settled_ps=settled,
                             eval_early_ps=e, eval_late_ps=e, eval_fall_early_ps=e,
                             eval_fall_late_ps=e, eval_opening_ps=e-10, eval_closing_ps=e+10,
                             rise_early_ps=f, rise_late_ps=f, fall_early_ps=f, fall_late_ps=f,
                             fast_opening_ps=f-10, fast_closing_ps=f+10,
                             x_late_ps=e+220, reset_late_ps=f+300))
    design = dict(inputs=["a"], cells=cells, banks=[dict(relays=len(rows))],
                  phases=["phase0"], evaluates=["eval0"])
    bank = dict(relays=rows, x_late_ps=400, reset_late_ps=480,
                fall_early_ps=100, rise_late_ps=180)
    return design, pulse_schedule.choose([bank])


def pins(design):
    return {cell["name"]: cell["pins"] for cell in design["cells"]}


class PulseGroupsTest(unittest.TestCase):
    def test_late_data_moves_to_late_enable_and_early_data_moves_back(self):
        design, plan = fixture()
        original = deepcopy(design)
        options = pulse_groups.options(design, plan)
        self.assertEqual(options, pulse_groups.options(design, plan))
        self.assertEqual(design, original)
        self.assertEqual(options[0]["pin"], "E")
        self.assertEqual(options[0]["gain_ps"], 160)
        pulse_groups.regroup(design, options[0])
        self.assertEqual(pins(design)["l0_0"]["E"], "e1")
        self.assertEqual(pins(design)["l0_2"]["E"], "e0")
        self.assertEqual(Counter(p["E"] for p in pins(design).values() if "E" in p),
                         Counter(p["E"] for p in pins(original).values() if "E" in p))
        for name, before in pins(original).items():
            for pin in before.keys() - {"E"}:
                self.assertEqual(pins(design)[name][pin], before[pin])
        with self.assertRaisesRegex(ValueError, "stale"):
            pulse_groups.regroup(design, options[0])

    def test_fast_skew_pairs_early_fast_with_early_enable(self):
        design, plan = fixture(skew_fast=True)
        moves = pulse_groups.options(design, plan, limit=100)
        fast = next(move for move in moves if move["pin"] == "FAST")
        pulse_groups.regroup(design, fast)
        for i in range(4):
            self.assertEqual(pins(design)[f"l0_{i}"]["FAST"], f"f{i//2}")

    def test_measured_margins_can_redirect_the_critical_swap(self):
        design, plan = fixture()
        margins = {f"l0_{i}": dict(setup=0 if i == 1 else 300, hold=0 if i == 3 else 300)
                   for i in range(4)}
        move, = pulse_groups.options(design, plan, limit=1, margins=margins)
        self.assertEqual({c["relay"] for c in move["changes"]}, {"l0_1", "l0_3"})
        del margins["l0_1"]
        with self.assertRaisesRegex(ValueError, "every pulse relay"):
            pulse_groups.options(design, plan, margins=margins)

    def test_transfer_checks_all_branch_loads_and_keeps_each_leaf_live(self):
        design, plan = fixture()
        move = dict(kind="pulse", pin="E", stage=0, fanout_limit=3,
                    changes=[{"relay": "l0_2", "from": "e1", "to": "e0"}])
        with self.assertRaisesRegex(ValueError, "fanout"):
            pulse_groups.regroup(design, move)
        move["fanout_limit"] = 4
        pulse_groups.regroup(design, move)
        move["changes"][0]["relay"] = "l0_3"
        move["fanout_limit"] = 5
        with self.assertRaisesRegex(ValueError, "empty pulse leaf"):
            pulse_groups.regroup(design, move)

    def test_shared_roots_do_not_permit_cross_dot_swaps(self):
        design, plan = fixture(("d0_", "d1_"))
        move = dict(kind="pulse", pin="E", stage=0, changes=[
            {"relay": "d0_l0_0", "from": "d0_e0", "to": "d1_e1"},
            {"relay": "d1_l0_2", "from": "d1_e1", "to": "d0_e0"}])
        original = deepcopy(design)
        with self.assertRaisesRegex(ValueError, "stale"):
            pulse_groups.regroup(design, move)
        self.assertEqual(design, original)
        options = pulse_groups.options(design, plan, limit=100)
        self.assertTrue(options)
        for move in options:
            self.assertEqual(len({c["relay"].split("_")[0] for c in move["changes"]}), 1)

    def test_reject_incomplete_tree_and_timing(self):
        design, plan = fixture()
        design["sha256"] = {"mapped.v": "parent"}
        with self.assertRaisesRegex(ValueError, "stale schedule"):
            pulse_groups.options(design, dict(plan, mapped_sha256="other"))
        plan["stages"][0]["relays"].pop()
        with self.assertRaisesRegex(ValueError, "every pulse relay"):
            pulse_groups.options(design, plan)
        pins(design)["e0_buf"]["A"] = "missing"
        with self.assertRaisesRegex(ValueError, "unconnected pulse net"):
            pulse_groups.options(design, plan)


if __name__ == "__main__":
    unittest.main()
