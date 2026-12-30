"""Check both no-FAST masters and the measured relay cascade offline."""

from decimal import Decimal
from hashlib import sha256
import json
import unittest

from surfing.fast_cells import layout, probe
from surfing.autocell.test_route import RoutingTests
from surfing.layout.compare import flatten, match, read

HERE = layout.HERE
REPORT = json.loads((HERE / "static.json").read_text())
PROBE = json.loads((HERE / "probe.json").read_text())


class StaticCells(unittest.TestCase):
    def test_physical_views(self):
        fold = layout.fold
        self.assertEqual(fold.digest(layout.SOURCE), REPORT["schematic_sha256"])
        for name, digest in REPORT["sha256"].items():
            self.assertEqual(fold.digest(HERE / name), digest)
        self.assertEqual(REPORT["abutment"]["items"], 0)
        self.assertEqual(REPORT["abutment"]["instances"], 8)
        macros = []
        for name, sites in zip(layout.MASTERS, (8, 10), strict=True):
            record = REPORT["cells"][name]
            pair, cell, stats = layout.synthesize(name)
            self.assertEqual(cell.width, 460*sites)
            self.assertEqual(cell.width*fold.HEIGHT/1e6, record["area_um2"])
            self.assertEqual(sha256(cell.script().encode()).hexdigest(), record["tcl_sha256"])
            self.assertEqual(stats, record["route"])
            self.assertEqual(fold.directions(pair), record["directions"])
            draw = fold.draw if name == "sbuf_static" else layout.draw_and
            _, terminals, signals = draw(pair, cell.width)
            RoutingTests().check_metal(cell, terminals, signals, stats)
            macros.append(fold.macro(cell, record["directions"]))
            self.assertTrue(record["gds_roundtrip_match"] and record["mos_graph_match"])
            self.assertEqual((record["drc_errors"], record["access_drc_errors"]), (0, 0))
        self.assertEqual((HERE / "static.lef").read_text(),
                         "VERSION 5.8 ;\n" + "".join(macros) + "END LIBRARY\n")

    def test_extracted_devices(self):
        source = read(layout.SOURCE.read_text())
        models = read((HERE / "static.spice").read_text())
        self.assertEqual(models.keys(), REPORT["cells"].keys())
        for name, (ports, params, body) in models.items():
            record = REPORT["cells"][name]
            self.assertEqual(ports, record["ports"])
            self.assertEqual(ports, source[name][0])
            self.assertNotIn("fast", ports)
            fets = [row for row in body if row[0][0].startswith("x")]
            extracted = list(flatten({name: (ports, params, fets)}, name))
            self.assertEqual(len(extracted), record["drawn_fets"])
            match(list(flatten(source, name)), extracted, {pin: pin for pin in ["0", *ports]})
            totals = {}
            for tokens, _ in body:
                if tokens[0].startswith("c"):
                    _, a, b, value = tokens
                    self.assertNotEqual(a, b)
                    self.assertTrue(value.endswith("f"))
                    for node in (a, b):
                        totals[node] = totals.get(node, 0) + Decimal(value[:-1])
            self.assertEqual({k: float(v) for k, v in totals.items()}, record["incident_wire_ff"])

    def test_probe(self):
        for path in (HERE / "static.spice", HERE.parent / "boost_power/weak.spice",
                     HERE.parent / "and.spice", HERE.parent / "models.sha256"):
            self.assertEqual(layout.fold.digest(path), PROBE["sha256"][path.name])
        self.assertEqual(PROBE["words"], list(probe.WORDS))
        self.assertEqual(PROBE["skew_ps"], list(probe.SKEW))
        self.assertEqual(PROBE["loads_ff"], list(probe.LOADS))
        self.assertEqual(PROBE["period_ps"], probe.PERIOD)
        self.assertEqual(set(PROBE["gates"]), set(probe.circuit()[1]))
        for name, data in PROBE["gates"].items():
            expected = sum((int(word[0]) if name.startswith("sbuf") else int(word == "11"))
                           == int(name.endswith("t")) for word in probe.WORDS)
            for key in ("delay_ps", "width_ps", "peak_v"):
                self.assertEqual(len(data[key]), expected)
            self.assertGreaterEqual(min(data["peak_v"]), .9*probe.sweep.VDD)
        for stages in PROBE["chain_6ff"].values():
            self.assertEqual(len(stages), 4)
            width = 250
            for stage in stages:
                self.assertAlmostEqual(stage["width_ps"]-width, stage["change_ps"], places=3)
                self.assertGreaterEqual(stage["peak_v"], .9*probe.sweep.VDD)
                width = stage["width_ps"]
            for stage in stages[1:3]:
                self.assertLessEqual(-5, stage["change_ps"])
                self.assertLessEqual(stage["change_ps"], 0)


if __name__ == "__main__":
    unittest.main()
