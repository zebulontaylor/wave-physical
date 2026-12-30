"""Rebuild the coupled dot-product benches from the archived router output."""

import gzip
from hashlib import sha256
from struct import iter_unpack
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest

from surfing.compile import emit
from surfing.compile_energy import stream, intervals


ROOT = Path(__file__).resolve().parents[1]
GRAPH = ROOT / "compile_route/evidence/partition/dot4_wave.json"
ARCHIVES = ROOT / "compile_energy/evidence/registered"
VECTORS = dict(train=ROOT / "compile_dot/dot4_wave.hex",
               test=ROOT / "compile_dot/dot4_wave_holdout.hex",
               stress=ARCHIVES / "stress.hex")


def unpack(parent, module, name):
    route = parent / name
    route.mkdir()
    path = ROOT / module / "evidence/routes"
    with tarfile.open(path / f"{name}.tar.xz") as archive:
        for item in archive:
            if item.isdir():
                continue
            member = Path(item.name)
            if not item.isfile() or member.parent != Path(name):
                raise ValueError(item.name)
            (route / member.name).write_bytes(archive.extractfile(item).read())
    if (route / "audit.json").read_bytes() != (path / f"{name}.json").read_bytes():
        raise ValueError("different physical audit")
    return route


class Coupled(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.g = stream.read(GRAPH)
        scratch = TemporaryDirectory()
        cls.addClassCleanup(scratch.cleanup)
        cls.work = Path(scratch.name)

    def matches(self, d, row):
        self.assertTrue(row["annotation"]["coupled"])
        for key, value in emit.metadata(d).items():
            if key != "pins":
                self.assertEqual(row[key], value, key)

    def test_held(self):
        folder = ROOT / "compile_tx2/evidence/routed"
        route = unpack(self.work, "compile_route", "dot4_tx2_spread")
        readings = stream.read(folder / "intervals.json")
        reference = stream.read(folder / "train.json")
        self.assertEqual(reference["read_ps"], 1915)
        for case, path in VECTORS.items():
            with self.subTest(case=case):
                row = stream.read(folder / f"{case}.json")
                rows = emit.vectors(path)
                self.matches(emit.layout(emit.design(self.g, rows), route=route), row)
                self.assertEqual(row["q"]["fixed"], case != "train")
                self.assertEqual(row["read_ps"], reference["read_ps"])
                self.assertEqual(row["verdict"], "pass")
                self.assertFalse(row["errors"])
                self.assertEqual(row["coverage"]["q_bits"], 10 * len(rows))
                self.assertGreaterEqual(min(row["q"]["margin_ps"]), 20)
                self.assertEqual(len(row["overlap"]), len(rows)-1)
                self.assertGreater(min(w["old_arithmetic_high"] for w in row["overlap"]), 0)
                diagnostic = stream.read(folder / f"{case}_diagnostics.json")
                self.assertEqual(diagnostic["samples_sha256"], row["samples_sha256"])
                for family in ("driver", "logic_input", "receiver"):
                    self.assertGreaterEqual(diagnostic[family]["joint_low"]["ps"], row["step_ps"])
                iv = gzip.decompress((folder / f"{case}.iv.gz").read_bytes())
                self.assertEqual(sha256(iv).hexdigest(), readings[case].pop("iv_sha256"))
                t, current = zip(*iter_unpack("<dd", iv))
                self.assertEqual(intervals.integrate(row, t, current), readings[case])

    def test_marginal_reset(self):
        folder = ROOT / "compile_tx2/evidence/routed"
        row = stream.read(folder / "stress.json")
        observations = stream.read(folder / "stress_diagnostics.json")
        worst = row["data_extrema"]["highest_trough"]
        self.assertEqual(worst["pair"], ["t149", "n149"])
        self.assertAlmostEqual(0.1*row["supply_v"] - worst["v"], 0.00493)
        for family in ("driver", "logic_input"):
            low = observations[family]["joint_low"]
            self.assertEqual(low["ps"], row["step_ps"])
            self.assertEqual(low["samples"], 2)
