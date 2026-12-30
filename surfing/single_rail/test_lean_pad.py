"""Check branch edits before rebuilding the two-bank dot."""

import unittest

from surfing.single_rail import balance, lean_pad, map as mapper


class LeanPadTest(unittest.TestCase):
    def setUp(self):
        self.design = dict(cells=[
            dict(name="g1", stage=0, type="xor2_1", pins=dict(A="a", B="b", X="n1")),
            dict(name="l0_1", stage=0, type=mapper.RELAY, pins=dict(D="n1", E="e", FAST="f", X="q1")),
        ])
        edits = [dict(sink=sink, count=count, cell=mapper.PREFIX + "clkdlybuf4s25_1")
                 for sink, count in (("g1/A", 1), ("l0_1/D", 2))]
        self.original = dict(edits=edits)
        balance.insert(self.design, edits)

    def test_reassign_and_compress(self):
        edits = lean_pad.revise(self.design, self.original, remove=["g1/A"], add=["g1/B"],
                                compress=["l0_1/D"], swaps=[("g1", "AB")])
        balance.insert(self.design, edits)
        short, gate, long, relay = self.design["cells"]
        self.assertEqual(short["pins"]["A"], "a")
        self.assertEqual(gate["pins"]["A"], "b")
        self.assertEqual(gate["pins"]["B"], short["pins"]["X"])
        self.assertEqual(long["type"], "dlygate4sd3_1")
        self.assertEqual(long["pins"]["A"], "n1")
        self.assertEqual(relay["pins"]["D"], long["pins"]["X"])

    def test_reject_control_edit(self):
        with self.assertRaisesRegex(ValueError, "delay sink"):
            lean_pad.revise(self.design, self.original, remove=[], add=["l0_1/E"],
                            compress=[], swaps=[])

    def test_reject_stale_plan(self):
        self.original["edits"][0]["sink"] = "g1/B"
        with self.assertRaisesRegex(ValueError, "routed loads"):
            lean_pad.revise(self.design, self.original, remove=[], add=[], compress=[], swaps=[])


if __name__ == "__main__":
    unittest.main()
