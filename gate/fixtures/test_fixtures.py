import unittest

from .check import EXPECTED, check


class FixtureTests(unittest.TestCase):
    def test_complete(self):
        for case, trace in EXPECTED.items():
            check(case, trace + "\n")

    def test_glitch_between_good_samples(self):
        trace = EXPECTED["pulse"].replace("D 70000", "D 67000 1\nD 68000 0\nD 70000")
        with self.assertRaisesRegex(ValueError, "pulse line 3"):
            check("pulse", trace)

    def test_wrong_delay_or_capture(self):
        for old, new in (("327000", "327001"), ("528000 3", "528000 2"),
                         ("455000 1", "455000 x"), ("E 688000", ""),
                         ("E 688000", "E 688000\nD 689000 0")):
            with self.subTest(new=new), self.assertRaises(ValueError):
                check("delay", EXPECTED["delay"].replace(old, new))
