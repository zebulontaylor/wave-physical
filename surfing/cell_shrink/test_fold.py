"""Recompute masks, metal connectivity, device sizes and cut2_tx2 area offline."""

from collections import defaultdict
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import fold
from compare import flatten, match, read
import test_route


HERE = fold.HERE
SURF = HERE.parent
REPORT = json.loads((HERE / "folded.json").read_text())
TIGHT = json.loads((SURF / "autocell/tight.json").read_text())


class FoldingTests(unittest.TestCase):
    def test_footprint(self):
        tile = json.loads((SURF / "compact_route/cut2_tx2.json").read_text())
        inset = json.loads((SURF / "dense/inset.json").read_text())
        sites = 0
        savings = 0
        for name, cell in REPORT["cells"].items():
            control = TIGHT["cells"][name]
            self.assertEqual(cell["height_um"], 5.44)
            self.assertEqual(cell["ports"], control["ports"])
            self.assertEqual(cell["directions"], control["directions"])
            self.assertLess(cell["area_um2"], inset["cells"][name]["area_um2"])
            n = tile["counts"][name]
            width = Decimal(str(cell["width_um"])) / Decimal("0.46")
            self.assertLess(width, tile["widths"][name])
            sites += n * width
            savings += n * (tile["widths"][name] - width)
        self.assertEqual(sites, 12480)
        self.assertEqual(savings, 2984)

    def test_extraction(self):
        # Check each transistor, without combining parallel devices. A different
        # split into fingers of the same total width would fail this comparison.
        source = read(fold.generate.example("tight")[0])
        decks = read((HERE / "folded.spice").read_text())
        self.assertEqual(set(decks), set(REPORT["cells"]))
        for name, (ports, params, body) in decks.items():
            record = REPORT["cells"][name]
            self.assertEqual(ports, source[name][0])
            self.assertEqual(params, {})
            devices, total = [], defaultdict(Decimal)
            for tok, opts in body:
                if tok[0].startswith("x"):
                    devices.append((tok, opts))
                else:
                    _, a, b, value = tok
                    self.assertNotEqual(a, b)
                    self.assertTrue(value.endswith("f"))
                    for node in (a, b):
                        total[node] += Decimal(value[:-1])
            self.assertEqual({k: float(v) for k, v in total.items()}, record["incident_wire_ff"])
            self.assertEqual(len(devices), record["logical_fets"])
            drawn = list(flatten({name: (ports, {}, devices)}, name))
            match(list(flatten(source, name)), drawn, {p: p for p in ["0", *ports]})
            self.assertTrue(record["mos_graph_match"] and record["gds_roundtrip_match"])
            self.assertEqual((record["drc_errors"], record["access_drc_errors"]), (0, 0))
        self.assertEqual(REPORT["abutment"]["instances"], 20)
        self.assertEqual(REPORT["abutment"]["items"], 0)
        for name, expected in REPORT["sha256"].items():
            self.assertEqual(fold.digest(HERE / name), expected)

    def test_routes(self):
        source, tops = fold.generate.example("tight")
        self.assertEqual(REPORT["schematic_sha256"], TIGHT["schematic_sha256"])
        self.assertEqual(REPORT["schematic_sha256"], sha256(source.encode()).hexdigest())
        abstracts = []
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "source.spice"
            path.write_text(source)
            for name in tops:
                with self.subTest(name=name):
                    record = REPORT["cells"][name]
                    pair, cell, stats = fold.synthesize(path, name)
                    self.assertEqual(stats, record["route"])
                    self.assertEqual(cell.width * fold.HEIGHT / 1e6, record["area_um2"])
                    self.assertEqual(sha256(cell.script().encode()).hexdigest(), record["tcl_sha256"])
                    self.assertEqual({k: list(v) for k, v in cell.pins.items()}, record["pin_centres_nm"])
                    _, terminals, ports = fold.draw(pair, cell.width)
                    test_route.RoutingTests().check_metal(cell, terminals, ports, stats)
                    vias = [r for r in fold.access(cell).rects if r[0] == "v2"]
                    self.assertEqual(len(vias), len(ports))
                    if name == "smaj":
                        self.assertEqual(fold.generate.drawing(cell, pair, stats),
                                         (HERE / "smaj.svg").read_text())
                    abstracts.append(fold.macro(cell, fold.directions(pair)))
                    # A flat well on an adjacent master can reach the boundary.
                    for layer, l, b, r, t in cell.rects:
                        if layer == "ndiff" and b >= fold.UPPER:
                            self.assertGreaterEqual(min(l, cell.width-r), 340)
                    self.assertCountEqual([p.device for row in pair.rows.values() for p in row],
                                          pair.devices)
        self.assertEqual((HERE / "folded.lef").read_text(),
                         "VERSION 5.8 ;\n" + "".join(abstracts) + "END LIBRARY\n")


if __name__ == "__main__":
    unittest.main()
