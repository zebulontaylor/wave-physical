"""Check that clock-tree edits only change the intended pulse pins."""

from copy import deepcopy
import unittest

from surfing.single_rail import lean_leaf, map as mapper


class ClockGroupsTest(unittest.TestCase):
    def setUp(self):
        cells = []
        phases = ["phase0", "phase1"]
        evaluates = ["eval0", "eval1"]
        for stage in range(2):
            fast = mapper.buffer_tree(cells, stage, phases[stage], 1)[0]
            enable = mapper.buffer_tree(cells, stage, evaluates[stage], 1, "e")[0]
            for i in range(2):
                cells.append(dict(name=f"l{stage}_{i}", stage=stage, type=mapper.RELAY,
                                  pins=dict(D=f"d{stage}_{i}", E=enable, FAST=fast, X=f"q{stage}_{i}")))
        cells.insert(0, dict(name="g1", stage=0, type=mapper.BUFFER, pins=dict(A="a0", X="d0_0")))
        self.design = dict(cells=cells, phases=phases, evaluates=evaluates, banks=[{}, {}])

    def test_parallel_fast_and_staggered_e(self):
        before = deepcopy(self.design)
        lean_leaf.regroup(self.design, early_e=[0], fast_a=[1], late1=[1])
        cells = {cell["name"]: cell for cell in self.design["cells"]}
        self.assertEqual(cells["clk0"]["pins"]["A"], "phase0")
        self.assertEqual(cells["buf0_1"]["pins"]["A"], "phase0")
        self.assertEqual(cells["ebuf0_1"]["pins"]["A"], "eroot0")
        self.assertEqual(cells["ebuf1_1"]["pins"]["A"], "eroot1")
        self.assertEqual(cells["l0_0"]["pins"]["E"], "eroot0")
        self.assertEqual(cells["l0_0"]["pins"]["FAST"], "leaf0_1")
        self.assertEqual(cells["l0_1"]["pins"]["E"], "eleaf0_1")
        self.assertEqual(cells["l0_1"]["pins"]["FAST"], "root0")
        self.assertEqual(cells["l1_0"]["pins"]["E"], "eroot1")
        self.assertEqual(cells["l1_1"]["pins"]["E"], "eleaf1_1")
        for old in before["cells"]:
            if old["name"] == "g1":
                self.assertEqual(old, cells["g1"])
            if old["type"] == mapper.RELAY:
                for pin in ("D", "X"):
                    self.assertEqual(old["pins"][pin], cells[old["name"]]["pins"][pin])

    def test_output_e_can_share_one_buffer(self):
        lean_leaf.regroup(self.design, early_e=[0], fast_a=[0])
        cells = {cell["name"]: cell["pins"] for cell in self.design["cells"]}
        self.assertNotIn("ebuf1_1", cells)
        for name in ("l1_0", "l1_1"):
            self.assertEqual(cells[name]["E"], "eroot1")
            self.assertEqual(cells[name]["FAST"], "root1")

    def test_reject_empty_or_ambiguous_branches(self):
        for group in ([], [0, 1], [1, 1], [2]):
            with self.subTest(group=group), self.assertRaisesRegex(ValueError, "invalid early_e"):
                lean_leaf.regroup(self.design, early_e=group, fast_a=[0])

    def test_three_parallel_e_branches(self):
        relay = deepcopy(next(c for c in self.design["cells"] if c["name"] == "l0_0"))
        relay["name"] = "l0_2"
        relay["pins"].update(D="d0_2", X="q0_2")
        self.design["cells"].append(relay)
        with self.assertRaisesRegex(ValueError, "invalid parallel_e"):
            lean_leaf.regroup(self.design, early_e=[0], fast_a=[0], parallel_e=[0])
        lean_leaf.regroup(self.design, early_e=[0], fast_a=[0], parallel_e=[2])
        pins = {cell["name"]: cell["pins"] for cell in self.design["cells"]}
        self.assertEqual(pins["ebuf0_1"]["A"], "eval0")
        self.assertEqual(pins["ebuf0_2"]["A"], "eval0")
        self.assertEqual(pins["l0_0"]["E"], "eroot0")
        self.assertEqual(pins["l0_1"]["E"], "eleaf0_1")
        self.assertEqual(pins["l0_2"]["E"], "eleaf0_2")

    def test_reject_clock_driving_data_pin(self):
        self.design["cells"][0]["pins"]["A"] = "phase0"
        with self.assertRaisesRegex(ValueError, "invalid clock load"):
            lean_leaf.regroup(self.design, early_e=[0], fast_a=[0])


if __name__ == "__main__":
    unittest.main()
