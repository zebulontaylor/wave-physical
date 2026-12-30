"""Check FAST selection on shared, chained and early-capture paths."""

from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import unittest

from surfing.compile.fast_select import explain, select


def gate(i, level, op, *args):
    return dict(id=i, level=level, op=op, args=list(args), invert=[False]*len(args))


def graph():
    # The early receiver taps relay 6 while relay 7 fans out to two gates.
    return dict(inputs=[0, 1], depth=4, capture_lead=1, outputs=[6, 8, 9, 10],
                output_invert=[False]*4, nodes=[
                    gate(2, 1, "sand", 0, 1),
                    gate(3, 2, "sbuf", 2), gate(4, 2, "sbuf", 2),
                    gate(5, 3, "sbuf", 3), gate(6, 3, "sbuf", 4), gate(7, 3, "sbuf", 4),
                    gate(8, 4, "sbuf", 5), gate(9, 4, "sand", 6, 7), gate(10, 4, "sxor", 7, 5)])


class FastSelection(unittest.TestCase):
    def test_profiles(self):
        g = graph()
        for profile, expected in (
                ("weak", set()), ("mixed", {3}), ("static", {3, 4, 5, 7}),
                ("products", {2}), ("off", {2, 3, 4, 5, 7})):
            with self.subTest(profile=profile):
                choices = select(g, profile)
                self.assertEqual({i for i, mode in choices.items() if mode == "off"}, expected)
                self.assertEqual(choices[10], "weak")
                self.assertTrue(all(choices[i] == "recharge" for i in (6, 8, 9)))
        rows = explain(g)
        self.assertEqual(rows[6]["fanout"], 2)
        self.assertIn("receiver", rows[6]["reason"])
        self.assertIn("two loads", rows[7]["reason"])

    def test_restore_only_the_affected_cone(self):
        g = graph()
        modes = select(g, "off", protect=iter([9]))
        self.assertEqual({i for i, mode in modes.items() if mode == "off"}, {3, 5})
        self.assertEqual(select(g, "off", protect=[10]), select(g, "weak"))
        for bad in ([0], [False], [11]):
            with self.assertRaisesRegex(ValueError, "gate ID"):
                select(g, protect=bad)
        with self.assertRaisesRegex(ValueError, "profile"):
            select(g, "other")

    def test_wire_capacitance_flags_only_loaded_xor3(self):
        g = dict(inputs=[0, 1, 2], depth=1, outputs=[3, 4], output_invert=[False]*2,
                 nodes=[gate(3, 1, "sxor3", 0, 1, 2), gate(4, 1, "smaj", 0, 1, 2)])
        rows = explain(g, "off", wire_ff={3: 20, 4: 22})
        self.assertTrue(all(row["assist"] == "weak" for row in rows.values()))
        self.assertFalse(any(row["needs_drive_review"] for row in rows.values()))
        self.assertTrue(explain(g, wire_ff={3: 20.001})[3]["needs_drive_review"])
        for bad in (-1, float("nan"), float("inf"), True):
            with self.assertRaisesRegex(ValueError, "capacitance"):
                select(g, wire_ff={3: bad})

    def test_tx2_dot(self):
        path = Path(__file__).resolve().parents[1]/"compile_route/evidence/partition/dot4_wave.json"
        g = json.loads(path.read_text())
        original = deepcopy(g)
        for profile, total in (("weak", 0), ("mixed", 18), ("static", 52),
                               ("products", 64), ("off", 116)):
            with self.subTest(profile=profile):
                modes = select(g, profile)
                self.assertEqual(Counter(modes.values()),
                                 Counter(off=total, recharge=128-total, weak=114))
                self.assertTrue(all(modes[i] != "off" for i in g["outputs"]))
                if profile == "mixed":
                    for node in g["nodes"]:
                        if modes[node["id"]] == "off":
                            self.assertEqual(node["op"], "sbuf")
                            self.assertNotEqual(modes.get(node["args"][0]), "off")
        self.assertEqual(g, original)
