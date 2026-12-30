"""Check each saved capacitance deck against its source circuit and drawn pins."""

from collections import Counter
from hashlib import sha256
import json
import unittest

from generate import CASES, HERE, HEIGHT, LAYOUT, NAMES, access, cell_edges, digest, drawings, lef, source
from compare import combine_parallel, flatten, read
from test_layout import inspect


class Views(unittest.TestCase):
    def test_relay_drawing(self):
        from drawing import drawing
        self.assertEqual((HERE/"sbuf.svg").read_text(), drawing())

    def test_profiles(self):
        for profile in CASES:
            with self.subTest(profile=profile):
                report = json.loads((HERE/f"{profile}.json").read_text())
                self.assertEqual(report["profile"], profile)
                self.assertEqual(set(report["cells"]), set(NAMES))
                for folder, key in ((HERE, "sha256"), (LAYOUT, "layout_sha256")):
                    for name, expected in report[key].items():
                        self.assertEqual(digest(folder/name), expected)
                text = source(profile)
                self.assertEqual(sha256(text.encode()).hexdigest(), report["schematic_sha256"])
                schematic = read(text)
                spice = (HERE/f"{profile}.spice").read_text()
                self.assertEqual(set(read(spice)), set(NAMES))
                macros = drawings(profile)
                abstract = lef(macros)
                self.assertEqual(abstract, (HERE/f"{profile}.lef").read_text())
                self.assertFalse(any(edges for _, _, edges in cell_edges(abstract).values()))
                for c in macros:
                    row = report["cells"][c.name]
                    expected = combine_parallel(flatten(schematic, c.name))
                    pins, drawn, caps = inspect(spice, c.name)
                    self.assertEqual(pins, schematic[c.name][0])
                    self.assertEqual(set(pins) | {"vss"}, set(c.labels))
                    self.assertEqual(Counter(combine_parallel(drawn)), Counter(expected))
                    self.assertEqual(len(drawn), row["drawn_fets"])
                    self.assertEqual(caps, row["incident_wire_ff"])
                    self.assertTrue(row["gds_roundtrip_match"] and row["mos_graph_match"])
                    self.assertEqual((row["drc_errors"], row["access_drc_errors"]), (0, 0))
                    self.assertEqual(row["area_um2"], c.width*HEIGHT/1e6)
                    self.assertEqual(row["width_um"], c.width/1000)
                    self.assertEqual(row["height_um"], HEIGHT/1000)
                    self.assertEqual(c.width % 460, 0)
                    self.assertEqual(row["pin_centres_nm"], {k: list(v) for k,v in c.pins.items()})
                    fixture = access(c)
                    for x, y in c.pins.values():
                        self.assertEqual(x % 460, 230)
                        self.assertIn(("v2", x-140, y-140, x+140, y+140), fixture.rects)
                    for layer, l, b, r, t in c.rects:
                        self.assertTrue(0 <= l < r <= c.width)
                        if layer == "m1" and b > 0 and t < HEIGHT:
                            self.assertGreaterEqual(min(b, HEIGHT-t), 380)
                        if layer == "m2":
                            self.assertGreaterEqual(min(b, HEIGHT-t), 325)
                self.assertEqual(report["abutment"]["instances"], len(NAMES)*4)
                self.assertEqual(report["abutment"]["items"], 0)

    def test_equal_circuits_at_reduced_width(self):
        self.assertEqual(lef(drawings("strong")), lef(drawings("short")))
        original = drawings("strong")
        for profile, sites in (("joined", 2), ("inset", 3)):
            self.assertEqual(source(profile), source("strong"))
            for a, b in zip(original, drawings(profile), strict=True):
                self.assertEqual(a.name, b.name)
                self.assertEqual(a.width-b.width, 460*sites)
                self.assertEqual(a.pins.keys(), b.pins.keys())
