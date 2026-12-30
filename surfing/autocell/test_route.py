"""Check connectivity from painted metal, independently of the search graph."""

from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from draw import Cell, HEIGHT, SURF, transistors
from generate import example, synthesize
from place import place
from route import route


def fixture(width, terminals):
    cell = Cell("fixture", width)
    for points in terminals.values():
        for x, y in points:
            cell.contact(x, y)
    return cell


def components(cell):
    """Flood through overlapping conductors, crossing layers only through V1."""
    def touches(a, b):
        layer, l, bottom, r, t = a
        other, x0, y0, x1, y1 = b
        return ((layer == other or "v1" in (layer, other))
                and x0 < r and x1 > l and y0 < t and y1 > bottom)

    boxes = {r for r in cell.rects if r[0] in ("m1", "m2", "v1")}
    while boxes:
        group = set()
        todo = [boxes.pop()]
        while todo:
            box = todo.pop()
            group.add(box)
            found = {other for other in boxes if touches(box, other)}
            todo.extend(found)
            boxes -= found
        yield group


class RoutingTests(unittest.TestCase):
    def check_route(self, cell, terminals, ports):
        stats = route(cell, terminals, ports)
        self.check_metal(cell, terminals, ports, stats)
        return stats

    def check_metal(self, cell, terminals, ports, stats):
        self.assertEqual(set(ports), set(cell.pins))
        self.assertEqual(stats["via_count"], sum(r[0] == "v1" for r in cell.rects))
        self.assertGreaterEqual(stats["via_count"], len(ports))
        self.assertGreater(stats["m1_nm"], 0)
        self.assertGreaterEqual(stats["m2_nm"], 0)
        points = [(name, "m1", x, y) for name, pads in terminals.items() for x, y in pads]
        points += [(name, *pad) for name, pad in cell.labels.items()]
        owners = []
        for group in components(cell):
            names = {name for name, layer, x, y in points
                     if any(layer == m and l < x < r and b < y < t for m, l, b, r, t in group)}
            self.assertEqual(len(names), 1, f"Short or floating metal in {group}")
            owners.extend(names)
        # A split net would have two connected components with the same name.
        self.assertCountEqual(owners, terminals.keys() | cell.labels.keys())
        for name, (x, y) in cell.pins.items():
            self.assertEqual(cell.labels[name], ("m2", x, y))
            self.assertEqual(x % 460, 230)
            self.assertEqual(y % 680, 340)
            self.assertGreaterEqual(min(x, cell.width-x), 520)
            self.assertGreaterEqual(min(y, HEIGHT-y), 630)
            self.assertIn(("m2", x-140, y-190, x+140, y+190), cell.rects)
        for (x, y), (u, v) in combinations(cell.pins.values(), 2):
            self.assertTrue(abs(x-u) >= 1040 or abs(y-v) >= 630)
        for layer, l, b, r, t in cell.rects:
            if layer == "m2":
                self.assertGreaterEqual(min(l, cell.width-r), 70)
                self.assertGreaterEqual(min(b, HEIGHT-t), 325)
            if layer == "m1" and b > 0 and t < HEIGHT:
                self.assertGreaterEqual(min(b, HEIGHT-t), 380)

    def test_actual_schematics(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp)/"source.spice"
            text, tops = example("auto")
            source.write_text(text)
            for name in tops:
                for pitch, rank in ((690, 0), (920, 1)):
                    with self.subTest(name=name, pitch=pitch):
                        placement = place([source], name, pitch=pitch, variant=rank)
                        self.check_route(*transistors(placement, reach=230 if pitch == 690 else 460))
        for width in ("0.55", "2.40"):
            with self.subTest(wn=width):
                self.check_route(*transistors(place([SURF/"and.spice"], "inv", {"wn": width})))

    def test_compact_transmitter(self):
        # Ten external signals compete with the two high-fanout internal nets.
        paths = [SURF/"and.spice", SURF/"io/io.spice", SURF/"io/fanout.spice"]
        p, cell, _, stats = synthesize(paths, "surf_tx4", pitch=480, tries=1)
        _, terminals, ports = transistors(p, reach=230)
        self.check_metal(cell, terminals, ports, stats)

    def test_congested_crossing(self):
        # Just one M2 column is far enough inside the cell for M3 access.
        nets = {"a": [(230, 1000), (1150, 4440)], "b": [(230, 2740), (690, 2140)],
                "c": [(230, 4440), (1150, 2740)]}
        cell = fixture(1380, nets)
        stats = self.check_route(cell, nets, tuple(nets))
        self.assertGreater(stats["passes"], 1)
        other = fixture(1380, nets)
        other.name = "renamed"
        self.assertEqual(stats, route(other, nets, tuple(nets)))
        self.assertEqual(cell.rects, other.rects)
        self.assertEqual(cell.pins, other.pins)

    def test_supplies_and_internal_junction(self):
        nets = {"vss": [(1150, 2740)], "vdd": [(2070, 1000)],
                "fanout": [(690, 1000), (1610, 2140), (2530, 4440)],
                "trigger": [(690, 2140), (2530, 2140)]}
        self.check_route(fixture(3220, nets), nets, ("trigger",))

    def test_nearby_contacts_on_distinct_tracks(self):
        nets = {"a": [(690, 2500)], "b": [(690, 2740)]}
        with self.assertRaisesRegex(ValueError, "too close"):
            route(fixture(1840, nets), nets, tuple(nets))

    def test_rejections_leave_no_partial_route(self):
        nets = {"a": [(690, 1000)], "b": [(1150, 2140)]}
        for width, terminals, ports, error in (
            (1840, {"a": nets["a"]}, ("a",), "Unassigned"),
            (1840, nets, ("unknown",), "distinct signal"),
            (1840, nets, ("a", "a"), "distinct signal"),
            (1840, nets | {"c": nets["a"]}, ("a",), "reused"),
            (1840, nets | {"a": [(720, 1000)]}, ("a",), "outside routing grid"),
            (920, {"a": nets["a"]}, ("a",), "Cannot reach"),
        ):
            with self.subTest(error=error):
                cell = fixture(width, nets if width == 1840 else terminals)
                before = cell.script()
                with self.assertRaisesRegex(ValueError, error):
                    route(cell, terminals, ports)
                self.assertEqual(cell.script(), before)
                self.assertFalse(cell.pins)


if __name__ == "__main__":
    unittest.main()
