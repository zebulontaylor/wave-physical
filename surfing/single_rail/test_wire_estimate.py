"""Check pre-route wire models against saved pin lists and edited mappings."""

import json
import os
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest

from surfing.single_rail import map as mapper, wire_estimate as wire
from surfing.wires.report import digest, extract


class WireEstimateTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.design = self.root / "design.json"
        self.spef = self.root / "estimated.spef"

    def test_held_out_nets(self):
        self.assertFalse(set(wire.TRAINING) & wire.HOLDOUT.keys())
        self.assertLessEqual(set(wire.HOLDOUT.values()), set(wire.TRAINING))
        for name in wire.HOLDOUT:
            with self.subTest(name=name), tarfile.open(wire.EVIDENCE / f"{name}.tar.xz") as archive:
                self.design.write_bytes(archive.extractfile("design.json").read())
                estimated = wire.estimate_rc(self.design)
                self.assertEqual(wire.write_spef(self.design, self.spef), self.spef)
                first = self.spef.read_text()
                wire.write_spef(self.design, self.spef)
                self.assertEqual(self.spef.read_text(), first)
                pins = json.load(archive.extractfile("route/nets.json"))
                rc, paths = extract(first, pins)
                self.assertEqual(rc.keys(), estimated.keys())
                self.assertEqual(len(paths), sum(len(net) - 1 for net in pins.values()))
                for net, values in rc.items():
                    self.assertAlmostEqual(values["cap_ff"], estimated[net]["cap_ff"], places=5)
                    self.assertAlmostEqual(values["max_res_ohm"], estimated[net]["resistance_ohm"],
                                           places=5)
                    self.assertEqual(values["coupling_ff"], 0)

    def test_partial_placement(self):
        cells = [
            dict(name="g", type="inv_1", stage=0, pins=dict(A="a", Y="n")),
            dict(name="r", type=mapper.RELAY, stage=0, pins=dict(D="n", E="e", FAST="f", X="sum")),
        ]
        design = dict(inputs=["a"], outputs=["sum"], phases=["f"], evaluates=["e"], cells=cells)
        self.design.write_text(json.dumps(design))
        box = dict(y_um=5, width_um=2, height_um=2.72)
        placement = dict(g=dict(box, master=mapper.PREFIX + "inv_1", x_um=0),
                         r=dict(box, master=mapper.RELAY, x_um=25))
        path = self.root / "placement.json"
        path.write_text(json.dumps(placement))
        placed = wire.estimate_rc(self.design, placement=path)
        self.assertEqual(placed, wire.estimate_rc(self.design, placement=placement))
        default = wire.estimate_rc(self.design)
        self.assertGreater(placed["n"]["cap_ff"], default["n"]["cap_ff"])
        self.assertGreater(placed["n"]["resistance_ohm"], default["n"]["resistance_ohm"])
        self.assertEqual(placed["sum"], default["sum"])
        cells[0]["type"] = "inv_2"
        self.design.write_text(json.dumps(design))
        self.assertEqual(wire.estimate_rc(self.design, placement=placement), default)
        del placement["g"]
        self.assertEqual(wire.estimate_rc(self.design, placement=placement), default)
        placement["r"]["height_um"] = 0
        with self.assertRaisesRegex(ValueError, "invalid placement"):
            wire.estimate_rc(self.design, placement=placement)

    def test_resized_gate_keeps_center_only_with_matching_pins(self):
        cells = [
            dict(name="g", type="xor2_1", stage=0, pins=dict(A="a", B="b", X="n")),
            dict(name="r", type=mapper.RELAY, stage=0, pins=dict(D="n", E="e", FAST="f", X="sum")),
        ]
        design = dict(inputs=["a", "b"], outputs=["sum"], phases=["f"], evaluates=["e"], cells=cells)
        parent = self.root / "route"
        parent.mkdir()
        (parent / "design.json").write_text(json.dumps(design))
        box = dict(y_um=5, width_um=2, height_um=2.72)
        placement = parent / "placement.json"
        placement.write_text(json.dumps(dict(
            g=dict(box, master=mapper.PREFIX + "xor2_1", x_um=0),
            r=dict(box, master=mapper.RELAY, x_um=25))))
        self.design.write_text(json.dumps(design))
        placed = wire.estimate_rc(self.design, placement=placement)
        default = wire.estimate_rc(self.design)
        self.assertNotEqual(placed["n"], default["n"])
        cells[0]["type"] = "xor2_4"
        self.design.write_text(json.dumps(design))
        self.assertEqual(wire.estimate_rc(self.design, placement=placement), placed)
        self.assertEqual(wire.estimate_rc(self.design, placement=json.loads(placement.read_text())), default)
        self.assertEqual(wire.write_spef(self.design, self.spef, placement=placement), self.spef)
        self.assertIn(f'*D_NET n {placed["n"]["cap_ff"] / 1000:.12g}', self.spef.read_text())
        cells[0]["pins"].update(A="b", B="a")
        self.design.write_text(json.dumps(design))
        self.assertEqual(wire.estimate_rc(self.design, placement=placement), default)
        cells[0].update(type="and2_4", pins=dict(A="a", B="b", X="n"))
        self.design.write_text(json.dumps(design))
        self.assertEqual(wire.estimate_rc(self.design, placement=placement), default)

    def test_invalid_connections(self):
        cells = [dict(name="g", type="inv_1", stage=0, pins=dict(A="a", Y="n"))]
        design = dict(inputs=["a"], outputs=["sum"], phases=[], evaluates=[], cells=cells)
        self.design.write_text(json.dumps(design))
        with self.assertRaisesRegex(ValueError, "missing driver or load"):
            wire.write_spef(self.design, self.spef)
        cells.append(dict(name="h", type="inv_1", stage=0, pins=dict(A="a", Y="n")))
        self.design.write_text(json.dumps(design))
        with self.assertRaisesRegex(ValueError, "multiple drivers"):
            wire.write_spef(self.design, self.spef)
        self.assertFalse(self.spef.exists())

    def test_saved_validation(self):
        report = json.loads((wire.EVIDENCE / "estimates/wire_validation.json").read_text())
        self.assertEqual(report["training"], list(wire.TRAINING))
        self.assertEqual(report["reference_placements"], wire.HOLDOUT)
        self.assertEqual(report["archive_sha256"].keys(), set(wire.TRAINING) | wire.HOLDOUT.keys())
        for name, value in report["archive_sha256"].items():
            self.assertEqual(digest(wire.EVIDENCE / f"{name}.tar.xz"), value)
        for source in ("wire_estimate.py", "sizes.py"):
            self.assertEqual(digest(Path(wire.__file__).with_name(source)), report["source_sha256"][source])
        for metric in ("data_ps", "clock_ps", "period_ps", "cap_ff", "max_res_ohm"):
            errors = report["errors"]
            self.assertLess(errors["fanout"][metric]["mae"], errors["ideal"][metric]["mae"])
        if os.getenv("SKY130HD"):
            liberty = Path(os.environ["SKY130HD"]) / mapper.TT
            actual = wire.validate(liberty)
            self.assertEqual(actual["min_period_ps"], report["min_period_ps"])
            self.assertEqual(actual["errors"], report["errors"])


if __name__ == "__main__":
    unittest.main()
