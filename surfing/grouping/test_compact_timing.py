"""Exercise pruned trees using the drawn one-dot and tile pin geometry."""

from collections import Counter
from copy import deepcopy
import json
import tempfile
from pathlib import Path
import unittest

from surfing.compact.design import circuit
from surfing.compact_route import route
from surfing.grouping.compact import reapply, timing
from surfing.grouping.group import Placement
from surfing.grouping.paths import measure
from surfing.grouping.place import Rows
from surfing.wires.build import connectivity


def fixture(path, design):
    """Use the compact deck with deterministic site rows, including mirrored cells."""
    graph = route.inputs(path, "cut2", "inset", design=design)
    lines = ["UNITS DISTANCE MICRONS 1000 ;"]
    row, site = 0, 2
    for i, (name, (kind, _)) in enumerate(graph["cells"].items()):
        width = graph["widths"][kind]
        if site+width > 498:
            row += 1
            site = 2
        orient = (("N", "FN"), ("FS", "S"))[row % 2][i % 2]
        status = "FIXED" if name.startswith("xb") else "PLACED"
        lines.append(f" - {name} {kind} + {status} ( {site*460} {row*5440} ) {orient} ;")
        site += width+3
    for i in range(row+1):
        orient = "N" if i % 2 == 0 else "FS"
        lines.append(f"ROW r{i} unithddbl 0 {5440*i} {orient} DO 500 BY 1 STEP 460 0 ;")
    for i, (name, direction) in enumerate(graph["ports"].items()):
        lines.append(f" - {name} + NET {name} + DIRECTION {direction.upper()} + USE SIGNAL\n"
                     "   + PORT + LAYER met2 ( -55 -100 ) ( 55 100 )\n"
                     f"   + PLACED ( {i*1000+55} 100 ) N ;")
    (path/"placed.def").write_text("\n".join(lines))
    return Placement(path), (path/"source.spice").read_text()


def fanout(graph):
    return Counter((src, sink.rsplit(":", 1)[1]) for src, sink in graph["branches"].values())


class TestCompactTiming(unittest.TestCase):
    def setUp(self):
        work = route.ROOT/"build/surfing/grouping"
        work.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=work)
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)

    def test_pruned_tree_and_period_replay(self):
        for design in ("dot4", "tile"):
            with self.subTest(design=design):
                layout, deck = fixture(self.path/design, design)
                before = deepcopy(layout)
                updated = timing(deck, layout)
                self.assertNotEqual(deck, updated)
                self.assertEqual(reapply(deck, layout.graph), updated)
                self.assertEqual(reapply(updated, layout.graph), updated)
                self.assertEqual(before.ports, layout.ports)
                self.assertEqual(before.fixed, layout.fixed)
                graph = connectivity(updated)
                self.assertEqual(fanout(graph), fanout(before.graph))
                self.assertTrue(any(k.startswith("cpadp") and "_b" in k for k in graph["cells"]))
                for alias, (src, sink) in graph["branches"].items():
                    old, old_sink = before.graph["branches"][alias]
                    self.assertEqual(old_sink, sink)
                    if alias.startswith("f"):
                        self.assertEqual(old.rsplit("_", 1)[0], src.rsplit("_", 1)[0])
                    else:
                        self.assertEqual(old, src)
                for name, pos in layout.instances.items():
                    if "_l" not in name or not name.startswith(("xp", "cpadp")):
                        self.assertEqual(pos, before.instances[name])
                    if name.startswith("cpad"):
                        self.assertEqual(graph["cells"][name], before.graph["cells"][name])
                for row in Rows(layout).row.values():
                    self.assertFalse(any(b[0]-a[1] == 460 for a, b in zip(row, row[1:])))
                another = circuit("cut2", 720, name=design)["deck"]
                replay = connectivity(reapply(another, layout.graph))
                for key in ("cells", "nets", "branches", "ports"):
                    self.assertEqual(graph[key], layout.graph[key])
                    self.assertEqual(graph[key], replay[key])
                if design == "tile":
                    report = measure(layout, updated)
                    self.assertEqual(report["distribution"]["tx"]["span_um"]["n"], 512)
                    for path in report["paths"].values():
                        self.assertEqual(set(path), {"tap", "branch", "leaf"})
                        self.assertTrue(set(path.values()) <= report["wires"].keys())

    def test_path_report_tracks_the_same_receivers(self):
        here = Path(__file__).resolve().parent
        report = json.loads((here/"compact_paths.json").read_text())
        stress = json.loads((here.parent/"compact_rc/evidence/rc.json").read_text())
        reference = report["reference_paths"]
        self.assertEqual(stress["annotation"]["spef_sha256"], reference["sha256"]["routed.spef"])
        self.assertEqual(stress["annotation"]["graph_sha256"], reference["sha256"]["graph.json"])
        self.assertLessEqual(stress["checks"]["timing"]["failures"].keys(),
                             reference["paths"].keys())
        for step in ("original", "data_placement", "regrouped"):
            for pin, path in report[step]["paths"].items():
                self.assertEqual(reference["paths"][pin]["tap"], path["tap"])
        before, after = (report[k] for k in ("data_placement", "regrouped"))
        for kind in ("tx", "tap"):
            self.assertEqual(before["distribution"][kind]["span_um"],
                             after["distribution"][kind]["span_um"])
        for kind in ("branch", "leaf"):
            for metric in ("p95", "maximum"):
                self.assertLess(after["distribution"][kind]["span_um"][metric],
                                before["distribution"][kind]["span_um"][metric])

    def test_reject_wrong_assignments(self):
        layout, deck = fixture(self.path/"dot4", "dot4")
        aliases = layout.graph["branches"]
        names = [n for n, (src, _) in aliases.items() if n.startswith("f")
                 and src.startswith(("p0_1_", "p0_2_"))]
        x, y = (next(n for n in names if aliases[n][0].startswith(f"p0_{i}_")) for i in (1, 2))
        aliases[x][0], aliases[y][0] = aliases[y][0], aliases[x][0]
        with self.assertRaisesRegex(ValueError, "changed spine or level"):
            reapply(deck, layout.graph)
        with self.assertRaisesRegex(ValueError, "mismatched placement"):
            timing(deck, layout)
        aliases[x][0] = aliases[y][0]
        with self.assertRaisesRegex(ValueError, "fanout changed"):
            reapply(deck, layout.graph)


if __name__ == "__main__":
    unittest.main()
