"""Check routed area accounting, replay packaging and stale evidence rejection."""

import json
from pathlib import Path
import shutil
import tarfile
from tempfile import TemporaryDirectory
import unittest

from surfing.single_rail import evidence, map as mapper, route
from surfing.wires.report import digest


def fixture(variant, pulse):
    folder = variant / "route"
    folder.mkdir(parents=True)
    cells = [
        dict(name="g", type="inv_1", stage=0, pins=dict(A="a", Y="n")),
        dict(name="delay", type="dlygate4sd3_1", stage=0, pins=dict(A="n", X="d")),
        dict(name="clk", type=mapper.BUFFER, stage=0, pins=dict(A="phase", X="leaf")),
    ]
    design = dict(inputs=["a"], outputs=["sum"], phases=["phase"], cells=cells)
    if pulse:
        design["evaluates"] = ["eval"]
        cells.append(dict(name="r", type=mapper.RELAY, stage=0,
                          pins=dict(D="d", E="eval", FAST="leaf", X="sum")))
        for name in evidence.PULSE:
            (folder / name).write_text("test model")
    else:
        cells.append(dict(name="r", type=mapper.LATCH, stage=0,
                          pins=dict(D="d", GATE="leaf", Q="sum")))
    mapper.emit(variant, design)
    hashes = {mapper.TT: "tt", "mapped.v": digest(variant / "mapped.v")}
    design["sha256"] = hashes
    (variant / "design.json").write_text(json.dumps(design))
    for name in evidence.MAPPING:
        shutil.copyfile(variant / name, folder / name)
    (variant / "balance.json").write_text(json.dumps(dict(
        mapped_sha256=hashes["mapped.v"], edits=[dict(cell=mapper.PREFIX + cells[1]["type"], count=1)])))
    (folder / "layout.tsv").write_text("dbu 1000\nrail_pins 8\nCore 5000 5000\nDie 10000 10000\n")
    rows = []
    nets = {}
    for i, cell in enumerate(cells):
        kind = cell["type"]
        master = kind if kind == mapper.RELAY else mapper.PREFIX + kind
        rows.append(f"logic\t{cell['name']}\t{master}\tR0\t{i*1000}\t0\t1000\t2000")
        for pin, net in cell["pins"].items():
            direction = "OUTPUT" if pin == mapper.output_pin(kind) else "INPUT"
            nets.setdefault(net, []).append((f"{cell['name']}:{pin}", direction))
    (folder / "cells.tsv").write_text("\n".join(rows))
    for port in ["a", "phase", "eval"] if pulse else ["a", "phase"]:
        nets[port].append((port, "OUTPUT"))
    nets["sum"].append(("sum", "INPUT"))
    pins, spef = [], ['*C_UNIT 1 PF', '*R_UNIT 1 OHM', '*DELIMITER :', '"PIN_CAP NONE"']
    for net, connections in nets.items():
        spef.extend([f"*D_NET {net} 0.001", "*CONN"])
        for pin, direction in connections:
            pins.append(f"{net}\t{pin}\t{direction}")
            port = ":" not in pin
            io = "I" if (direction == "OUTPUT") == port else "O"
            spef.append(f"{'*P' if port else '*I'} {pin} {io}")
        a, b = (pin for pin, _ in connections)
        spef.extend(["*CAP", f"1 {a} {b} 0.001", "*RES", f"1 {a} {b} 1", "*END"])
    (folder / "pins.tsv").write_text("\n".join(pins))
    (folder / "design.spef").write_text("\n".join(spef))
    (folder / "route.log").write_text("ROUTE routed=1 drc=0 antenna=0\n")
    (folder / "design.odb").touch()
    summary = route.audit(folder)
    summary.update(platform_sha256={mapper.TT: "tt"},
                   sha256={path.name: digest(path) for path in folder.iterdir()})
    route.write_json(folder / "summary.json", summary)


class EvidenceTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.variant = self.root / "variant"

    def test_generic_ports(self):
        design = dict(inputs=["i0", "i1"], outputs=["o0", "o1"], phases=["phase0"],
                      evaluates=["eval0"], unused_inputs=["i1"])
        groups = route.port_groups(design, design)
        self.assertEqual(groups["SR_INPUTS"], "i0 i1")
        self.assertEqual(groups["SR_OUTPUTS"], "o0 o1")
        for changed in (dict(inputs=["i1", "i0"]), dict(outputs=["o1", "o0"]),
                        dict(unused_inputs=[])):
            with self.assertRaises(ValueError):
                route.port_groups(design, dict(design, **changed))

    def test_unused_input_must_have_no_sinks(self):
        fixture(self.variant, True)
        folder = self.variant / "route"
        design = json.loads((folder / "design.json").read_text())
        design["inputs"].append("spare")
        with (folder / "pins.tsv").open("a") as pins:
            pins.write("\nspare\tspare\tOUTPUT\n")
        route.write_json(folder / "design.json", design)
        with self.assertRaisesRegex(ValueError, "spare"):
            route.audit(folder)
        design["unused_inputs"] = ["spare"]
        route.write_json(folder / "design.json", design)
        route.audit(folder)
        self.assertNotIn("spare", json.loads((folder / "rc.json").read_text()))
        design["unused_inputs"].append("a")
        route.write_json(folder / "design.json", design)
        with self.assertRaisesRegex(ValueError, "unused input a"):
            route.audit(folder)

    def test_replay(self):
        for pulse in (False, True):
            with self.subTest(pulse=pulse):
                self.variant = self.root / str(pulse)
                fixture(self.variant, pulse)
                summary, parts = evidence.inventory(self.variant)
                expected = {"logic", "clock", "padding", "pulse" if pulse else "latches"}
                self.assertEqual(parts, {key: dict(cells=1, area_um2=2.0) for key in expected})
                first = evidence.bundle(self.variant, self.root / f"{pulse}.xz")
                second = evidence.bundle(self.variant, self.root / f"{pulse}_copy.xz")
                self.assertEqual(first.read_bytes(), second.read_bytes())
                replay = self.root / f"replay_{pulse}"
                with tarfile.open(first) as archive:
                    self.assertNotIn("route/design.odb", archive.getnames())
                    archive.extractall(replay)
                self.assertEqual(evidence.inventory(replay), (summary, parts))

    def test_changed_mapping_and_models(self):
        fixture(self.variant, True)
        for name in ("mapped.v", "design.json", "route/design.spef", "route/pulse_relay.spice"):
            with self.subTest(name=name):
                path = self.variant / name
                original = path.read_bytes()
                path.write_bytes(original + b"\n")
                with self.assertRaises(ValueError):
                    evidence.inventory(self.variant)
                path.write_bytes(original)

    def test_rehashed_placement_and_summary(self):
        fixture(self.variant, False)
        folder = self.variant / "route"
        summary = json.loads((folder / "summary.json").read_text())
        for key in ("drc", "antennas", "core_area_um2", "cell_area_um2"):
            with self.subTest(key=key):
                route.write_json(folder / "summary.json", {**summary, key: 1})
                with self.assertRaisesRegex(ValueError, key):
                    evidence.inventory(self.variant)
        path = folder / "placement.json"
        placement = json.loads(path.read_text())
        placement["g"]["width_um"] *= 2
        route.write_json(path, placement)
        summary["sha256"][path.name] = digest(path)
        route.write_json(folder / "summary.json", summary)
        with self.assertRaisesRegex(ValueError, "placement"):
            evidence.inventory(self.variant)
