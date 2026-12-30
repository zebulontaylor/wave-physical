"""Keep paired DEF imports specific to declared metal additions."""

from unittest import TestCase

from surfing.compile_route.reextract import compare, delta, expected, signature


BASE = """UNITS DISTANCE MICRONS 1000 ;
NETS 2 ;
    - alpha ( u7 a )
      + ROUTED met2 ( 200 450 ) ( 660 * )
      NEW met2 ( 200 450 ) RECT ( -20 0 20 100 ) ;
    - beta ( u8 t )
      + ROUTED met2 ( 400 330 ) ( 600 * ) ;
END NETS
"""
CHANGED = BASE.replace("100 ) ;", "100 ) NEW met2 ( 200 450 ) RECT ( 0 0 80 120 ) ;")


class TestPairedImports(TestCase):
    def setUp(self):
        self.edit = dict(net="alpha", hole_nm=[205,455,275,565], rect_nm=[200,450,280,570])
        self.change = expected(dict(edits=[self.edit], layer="met2"))

    def test_geometry(self):
        compare(BASE, CHANGED, self.change)
        relative = CHANGED.replace("200 450 ) RECT ( 0 0 80 120", "250 460 ) RECT ( -50 -10 30 110")
        compare(BASE, relative, self.change)
        bad = [
            BASE,
            CHANGED.replace("80 120", "85 120"),
            CHANGED.replace("( 660 * )", "( 655 * )"),
            CHANGED.replace("u7 a", "u7 b"),
            CHANGED.replace("met2 ( 200 450 ) RECT", "met1 ( 200 450 ) RECT"),
            BASE.replace("600 * ) ;", "600 * ) NEW met2 ( 200 450 ) RECT ( 0 0 80 120 ) ;"),
        ]
        for bad_def in bad:
            with self.subTest(candidate=bad_def):
                self.assertRaises(ValueError, compare, BASE, bad_def, self.change)

    def test_empty_or_partial_coverage(self):
        self.assertRaises(ValueError, expected, dict(layer="met2", edits=[]))
        self.edit["hole_nm"][0] = 190
        self.assertRaises(ValueError, expected, dict(layer="met2", edits=[self.edit]))

    def test_distributed_comparison(self):
        self.assertEqual(signature("*DATE yesterday\n*CAP\n1 2 0.1"),
                         signature("*DATE today\n*CAP\n1 2 0.1"))
        self.assertNotEqual(signature("*CAP\n1 2 0.1"), signature("*CAP\n1 3 0.1"))
        a = ({"alpha":dict(cap_ff=5)}, {"x":2, "y":3})
        b = ({"alpha":dict(cap_ff=5.125)}, {"x":2, "y":2.5})
        self.assertEqual(delta(a,b), dict(changed_nets=1, changed_sinks=1,
                                         max_abs_cap_ff=.125, max_abs_path_ohm=.5))
        self.assertRaises(ValueError, delta, a, (b[0], {"x":2}))
