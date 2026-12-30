"""Exercise mixed-row planning and export without an OpenROAD invocation."""

import json
import os
import unittest
from collections import defaultdict
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from surfing.compile_io import interface, place
from surfing.compile_io.test_interface import rows, wires
from surfing.compile_route import route
from surfing.wires import clearance, report


def core(root, n, *, folded=True):
    graph = wires(n)
    lower, vectors = root / "wires.json", root / "wires.hex"
    lower.write_text(json.dumps(graph))
    vectors.write_text("".join(f"{x:x} {y:x}\n" for x, y in rows(graph)))
    # The placement under test starts with any legal custom seed. Avoid
    # expensive core refinement when testing many independent bank sizes.
    with patch.object(route.Seed, "refine"):
        return route.prepare(root / "core", lower, vectors, folded=folded)


class MixedRows(unittest.TestCase):
    def test_variable_banks(self):
        for n in (1, 3, 8, 9, 33, 65):
            with self.subTest(inputs=n), TemporaryDirectory() as tmp:
                d, source = core(Path(tmp), n, folded=n != 8)
                before = deepcopy(source.graph), source.tcl()
                attached = interface.attach(d, source.graph)
                layout, bands, die = place.banks(source, attached)
                self.assertEqual(before, (source.graph, source.tcl()))
                self.assertEqual(attached["graph"]["core_um"], source.graph["core_um"])
                again, _, _ = place.banks(source, attached)
                self.assertEqual(layout.tcl(), again.tcl())
                g = layout.graph
                self.assertEqual(layout.fixed, g["cells"].keys())
                self.assertEqual(layout.ports.keys(), g["ports"].keys())
                self.assertEqual([kind for kind, count in bands], ["unithd", "unithddbl", "unithd"])
                self.assertTrue(all(count > 0 and not count % 2 for kind, count in bands))
                self.assertEqual(bands[1][1], len(source.rows) + len(source.rows) % 2)
                bottom, top = g["hd_rows"]
                for name, (x, y, o) in source.instances.items():
                    self.assertEqual(layout.instances[name], (x, y + 2720 * bottom, o))
                occupied = defaultdict(set)
                x0, y0, _, sites, _ = source.rows[0]
                x0, y0, sites = map(int, (x0, y0, sites))
                height = bottom + 2 * bands[1][1] + top
                self.assertLessEqual(y0 + 2720 * height, die[1] - 10000)
                self.assertLessEqual(g["cell_area_um2"], height * sites * 1.2512 * g["target_utilization"])
                for name, (x, y, orient) in layout.instances.items():
                    master = g["physical_kinds"][name]
                    width = g["widths"][master]
                    start, rx = divmod(x - x0, 460)
                    row, ry = divmod(y - y0, 2720)
                    self.assertEqual((rx, ry), (0, 0))
                    self.assertTrue(0 <= start <= sites - width and 0 <= row < height)
                    short = master.startswith(interface.HD)
                    self.assertEqual(short, row < bottom or row >= height - top)
                    relative = row if short else (row - bottom) // 2
                    self.assertIn(orient, ("FS", "S") if relative % 2 else ("N", "FN"))
                    if not short:
                        self.assertEqual((row - bottom) % 2, 0)
                    for index in range(row, row + (1 if short else 2)):
                        span = set(range(start, start + width))
                        self.assertFalse(span & occupied[index])
                        occupied[index].update(span)
                self.assertEqual(len(set(layout.ports.values())), len(layout.ports))
                for layer, a, b, c, e in layout.ports.values():
                    self.assertTrue(0 <= a < c <= die[0] and 0 <= b < e <= die[1])
                    if layer == "met2":
                        self.assertTrue(b == 0 or e == die[1])
                        self.assertEqual((a + c) // 2 % 460, 230)
                    else:
                        self.assertEqual(layer, "met3")
                        self.assertTrue(a == 0 or c == die[0])
                        self.assertEqual((b + e) // 2 % 680, 340)

    def test_wrong_connections_and_capacity(self):
        with TemporaryDirectory() as tmp:
            d, source = core(Path(tmp), 9)
            attached = interface.attach(d, source.graph)
            graph = attached["graph"]
            boost = attached["banks"]["launch"][0][3]
            graph["nets"][graph["cells"][boost][1]["Y"]] = {boost + ":Y": "output"}
            with self.assertRaisesRegex(ValueError, "missing custom target"):
                place.banks(source, attached)
        with self.assertRaisesRegex(ValueError, "bank requires"):
            place.shelves(12, [(0, 10, 2, [])])

    @unittest.skipUnless(os.environ.get("SKY130HD"), "export requires the SKY130 HD LEF")
    def test_views_and_replay(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            d, source = core(root, 9)
            path = root / "mixed"
            graph = place.prepare(path, d, source)
            preflight = json.loads((path / "preflight.json").read_text())
            self.assertEqual(graph["deck_sha256"], report.digest(path / "source.spice"))
            self.assertEqual(graph["cell_area_um2"], round(sum(preflight["occupied_um2"].values()), 4))
            self.assertEqual(preflight["physical_cells"], len(graph["cells"]))
            edges = clearance.cell_edges((path / "cells.lef").read_text())
            self.assertEqual(edges.keys(), graph["counts"].keys())
            for kind, (width, height, _) in edges.items():
                self.assertEqual(width, 460 * graph["widths"][kind])
                self.assertEqual(height, 2720 if kind.startswith(interface.HD) else 5440)
            netlist = (path / "graph.v").read_text()
            for name, (_, conn) in graph["cells"].items():
                (line,) = [
                    s
                    for s in netlist.splitlines()
                    if s.startswith(graph["physical_kinds"][name] + " " + name + " ")
                ]
                for pin, net in conn.items():
                    self.assertIn(f".{pin}({net})", line)
            (path / "placement.tcl").write_text("")
            with self.assertRaisesRegex(ValueError, "changed registered input placement.tcl"):
                place.validate(path, d, source)


if __name__ == "__main__":
    unittest.main()
