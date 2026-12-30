"""Exercise the partition and measured detour passes without the router."""

import json
import unittest
from hashlib import sha256
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from surfing.compile_rc import Scorer
from surfing.compile_route.partition import blocks, choose, control, links, spectral
from surfing.compile_route.planner import legal
from surfing.compile_route.route import prepare, run, write
from surfing.compile_route.test_route import parity
from surfing.wires.report import group


def fixture(path):
    write(path / "graph.json", parity())
    (path / "train.hex").write_text("0 0\n1 1\n7 1\n")
    return prepare(path / "base", path / "graph.json", path / "train.hex")[1]


def snapshot(layout):
    measured = {
        n: {k: r[k] for k in ("cap_ff", "max_res_ohm")}
        for n, r in Scorer(layout).rows().items()
        if group(n) in ("data", "leaf", "branch")
    }
    identity = {k: layout.graph[k] for k in ("lower_sha256", "dense_spice_sha256", "narrow_spice_sha256")}
    identity["source_placement_sha256"] = sha256(layout.tcl().encode()).hexdigest()
    return {
        "identity": identity,
        "measured": measured,
        "loads_sha256": sha256(json.dumps(measured, sort_keys=True).encode()).hexdigest(),
    }


class Partition(unittest.TestCase):
    def test_alias_affinity(self):
        nets = {
            "d0": {"port": "output", "u:z": "input", "v:b": "input"},
            "t0": {"u:t": "output", "x:p": "input"},
            "n0": {"u:n": "output", "x:q": "input"},
        }
        graph = links(SimpleNamespace(instances=["u", "v", "x"], graph={"nets": nets}))
        self.assertGreater(graph["u"]["v"], 0)
        self.assertEqual(graph["u"]["v"], graph["v"]["u"])
        self.assertGreater(graph["x"]["u"], graph["u"]["v"])
        self.assertEqual(graph["x"]["v"], 0)

    def test_disconnected_regions(self):
        keys = list(range(36))
        graph = {k: {j: 1.0 for j in keys if k != j and k % 2 == j % 2} for k in keys}
        mass = dict.fromkeys(keys, 8)
        _, a, b = spectral(keys, graph, mass, Random(37))
        self.assertEqual({tuple(sorted(a)), tuple(sorted(b))}, {tuple(keys[::2]), tuple(keys[1::2])})

    def test_reproducible_regions_and_legal_poses(self):
        with TemporaryDirectory() as tmp:
            layout = fixture(Path(tmp))
            old = layout.tcl()
            regions = blocks(layout, 37)
            self.assertCountEqual(
                [k for region in regions for k in region], layout.instances.keys() - layout.fixed
            )
            first, report, _ = choose(layout, 37)
            second, repeated, _ = choose(layout, 37)
            self.assertEqual(first.tcl(), second.tcl())
            self.assertEqual(report, repeated)
            self.assertEqual(first.ports, layout.ports)
            self.assertEqual(layout.tcl(), old)
            legal(first, layout)

    def test_no_measured_detours_retains_original(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            layout = fixture(path)
            saved = path / "control.json"
            write(saved, snapshot(layout))
            selected, report, output = choose(layout, 37, saved)
            self.assertIs(selected, layout)
            self.assertEqual(report["focus"], {})
            self.assertEqual(report["selected"], "original")
            write(saved, output)
            self.assertEqual(control(layout, saved), snapshot(layout))

    def test_reject_changed_measurements_or_poses(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            layout = fixture(path)
            saved = path / "control.json"
            data = snapshot(layout)
            next(iter(data["measured"].values()))["cap_ff"] += 1
            write(saved, data)
            with self.assertRaisesRegex(ValueError, "loads"):
                control(layout, saved)
            data["identity"]["source_placement_sha256"] = "different"
            write(saved, data)
            with self.assertRaisesRegex(ValueError, "placement"):
                control(layout, saved)

    def test_retry_would_invalidate_measured_poses(self):
        with self.assertRaisesRegex(ValueError, "one placement"):
            run(None, None, None, wire_control=Path("baseline"), attempts=2)

    def test_saved_limits_and_decisions(self):
        evidence = Path(__file__).parent / "evidence/partition"
        tile = Path(__file__).parents[1] / "compile_io/evidence/tiled/partition.json"
        for path in (evidence / "dot.json", tile, evidence / "increment.json", evidence / "rv32.json"):
            data = json.loads(path.read_text())
            result = data.get("repair", data)
            self.assertEqual(result["selected"], "candidate")
            before, after = result["before"], result["after"]
            for family, metrics in before["families"].items():
                for field in ("cap_ff", "max_res_ohm"):
                    self.assertLessEqual(
                        after["families"][family][field]["maximum"], metrics[field]["maximum"]
                    )
            if "repair" in data:
                weights = [
                    sum(data["measured"][n]["cap_ff"] * pair[i] for n, pair in result["focus"].items())
                    for i in range(2)
                ]
                self.assertEqual(weights, result["weighted_load_ff2"])
                self.assertLess(weights[1], weights[0])
            for field in ("peak_demand", "highest_five_percent_mean"):
                self.assertLess(
                    after["pressure"][field], before["pressure"][field] * (1.05 if "repair" in data else 1)
                )
