"""Check physical library selection without starting the router or ngspice."""

from argparse import ArgumentParser, ArgumentError
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.compile import area, emit
from surfing.compile_energy.fixture import fixture
from surfing.compile_energy.profile import alternate
from surfing.compile_io import bench, inventory
from surfing.compile_io import route as registered
from surfing.compile_route import route
from surfing.wires.build import macro_text
from surfing.wires.report import digest


class Libraries(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.graph, burst = fixture()
        self.lower, self.vectors = self.root/"tx.json", self.root/"tx.hex"
        self.lower.write_text(json.dumps(self.graph))
        self.vectors.write_text(burst)
        self.rows = emit.vectors(self.vectors)
        self.lef = emit.AUTO.parent/"boost_power/weak.lef"

    def test_profile_selection(self):
        p = ArgumentParser(exit_on_error=False)
        emit.profile_options(p)
        with self.assertRaises(ArgumentError):
            p.parse_args(["--weak", "--tight"])
        with self.assertRaises(ValueError):
            emit.design(self.graph, self.rows, folded=False, weak=True)
        with self.assertRaisesRegex(ValueError, "unknown"):
            emit.library("missing", ["sand"])
        for options, family in (({}, "folded"), (dict(folded=False), "tight"), (dict(weak=True), "weak")):
            d = emit.layout(emit.design(self.graph, self.rows, **options))
            self.assertEqual(d["profile"], family)
            self.assertEqual(set(d["cell_files"]), {family+".spice", "narrow.spice"})
            self.assertIn(f'.include "{family}.spice"', d["deck"])
        self.assertEqual(d, alternate(self.graph, self.rows, self.lef))

    def test_tampered_library(self):
        folder = self.root/"boost_power"
        folder.mkdir()
        for suffix in (".lef", ".json", ".spice"):
            source = self.lef.with_suffix(suffix)
            (folder/source.name).write_bytes(source.read_bytes())
        with patch.object(emit, "AUTO", self.root/"autocell"):
            for suffix in (".lef", ".spice"):
                target = folder/self.lef.with_suffix(suffix).name
                original = target.read_bytes()
                target.write_bytes(original+b"\n")
                with self.assertRaisesRegex(ValueError, "differs from the measured cells"):
                    emit.library("weak", ["sand"])
                target.write_bytes(original)

    @patch.object(route.Seed, "refine")
    def test_tx2_placement(self, refine):
        out = self.root/"weak"
        d, layout = route.prepare(out, self.lower, self.vectors, weak=True)
        g = layout.graph
        self.assertEqual(g["profile"], "weak")
        self.assertEqual(g["control_profile"], "narrow")
        self.assertEqual(g["counts"]["surf_tx2"], 8)
        self.assertEqual(g["physical_kinds"], d["physical_kinds"])
        self.assertEqual(g["dense_spice_sha256"], digest(self.lef.with_suffix(".spice")))
        self.assertEqual(g["narrow_spice_sha256"], digest(emit.AUTO/"narrow.spice"))
        hashes = {"weak": g["dense_spice_sha256"], "narrow": g["narrow_spice_sha256"]}
        emit.check_profiles(g, "weak", hashes)
        for key in ("profile", "control_profile", "ladder", "dense_spice_sha256", "narrow_spice_sha256"):
            with self.assertRaisesRegex(ValueError, "library differs"):
                emit.check_profiles(g | {key: None}, "weak", hashes)
        lef = (out/"cells.lef").read_text()
        for name in g["counts"]:
            path = self.lef if name in emit.ARITY else emit.AUTO/"narrow.lef"
            self.assertEqual(macro_text(lef, name), macro_text(path.read_text(), name))
        total = area.inventory(self.graph, weak=True)
        self.assertEqual(total["lef_sha256"]["weak.lef"], digest(self.lef))
        self.assertEqual(total["cell_area_um2"], g["cell_area_um2"])
        self.assertEqual(total["counts"], g["counts"])

    def test_registered_boundary(self):
        d = bench.design(self.graph, self.rows, weak=True)
        weak = inventory.inventory(self.graph, weak=True)
        folded = inventory.inventory(self.graph)
        self.assertEqual(d["profile"], "weak")
        self.assertIn('.include "weak.spice"', d["deck"])
        self.assertEqual(weak["cell_area_um2"], d["annotation"]["cell_area_um2"])
        self.assertEqual(weak["boundary_area_um2"], folded["boundary_area_um2"])
        self.assertLess(weak["core_cell_area_um2"], folded["core_cell_area_um2"])

    @unittest.skipUnless(os.environ.get("SKY130HD"), "needs the HD master library")
    @patch("surfing.compile_route.execute._invoke")
    @patch.object(route.Seed, "refine")
    def test_registered_rebuild(self, refine, invoke):
        out = self.root/"registered"
        args = out, self.lower, self.vectors
        registered.run(*args, weak=True, inputs_only=True)
        registered.check(*args, weak=True)
        with self.assertRaisesRegex(ValueError, "differs"):
            registered.check(*args)
        invoke.assert_not_called()
