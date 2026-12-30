"""Check archive binding and shared-window optimization without running a physical job."""

from copy import deepcopy
from io import BytesIO
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest

from surfing.single_rail import fit_banks, map as mapper, pulse_groups, tile_map, tile_opt, tile_vectors


P24 = tile_map.ARCHIVE.with_name("carry5.tar.xz")


class TileOptimizationTest(unittest.TestCase):
    def test_archive_and_packed_arithmetic(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            tile = tile_map.compile_tile(out, P24)
            self.assertEqual([bank["relays"] for bank in tile["banks"]], [60, 40])
            self.assertIn(P24.name, tile["sha256"])
            self.assertEqual((out / "mapped.v").read_text(), tile_map.netlist(tile))
            for word, _ in tile_vectors.stimuli()["training"]:
                bits = mapper.evaluate(tile, word)
                outputs = {c["pins"]["X"]: bits[c["name"]] for c in tile["cells"]
                           if c["type"] == mapper.RELAY and c["stage"] == 1}
                packed = sum(outputs[net] << i for i, net in enumerate(tile_map.OUTPUTS))
                self.assertEqual(packed, tile_vectors.tile(word))

    def test_reject_modified_mapping(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "changed.tar.xz"
            with tarfile.open(P24) as source, tarfile.open(path, "w:xz") as target:
                for name in ("route/summary.json", "design.json", "mapped.v",
                             "route/design.json", "route/mapped.v"):
                    data = source.extractfile(name).read()
                    if name == "mapped.v":
                        data += b"\n"
                    member = tarfile.TarInfo(name)
                    member.size = len(data)
                    target.addfile(member, BytesIO(data))
            with self.assertRaisesRegex(ValueError, "mapped.v differs"):
                tile_map.load_dot(path)
            with self.assertRaisesRegex(ValueError, "16-bit operands"):
                tile_map.load_dot(P24.with_name("tile_lean2.tar.xz"))

    def test_reassign_only_local_e_pins(self):
        tile = tile_map.assemble(tile_map.load_dot(P24))
        old = deepcopy(tile)
        relays, _, _ = pulse_groups._trees(tile)
        first = {name: (1000, -100) for name, cell in relays.items() if cell["stage"] == 0}
        first["d2_l0_172"] = (1300, -200)
        first["d1_l0_272"] = (1200, -200)
        bank = {"relays": [dict(name=name, eval_opening_ps=200 if name.endswith("_236") else 100)
                          for name in first]}
        changes = list(tile_opt._proposals(tile, first, bank))
        self.assertEqual([c["relay"] for c in changes[:2]], ["d2_l0_172", "d1_l0_272"])
        pulse_groups.regroup(tile, dict(kind="pulse", stage=0, pin="E", changes=changes,
                                        fanout_limit=tile_opt.FANOUT_LIMIT))
        _, _, fanout = pulse_groups._trees(tile)
        for change in changes:
            self.assertLessEqual(fanout[change["to"]], tile_opt.FANOUT_LIMIT)
            self.assertEqual(change["relay"][:3], change["to"][:3])
        for a, b in zip(old["cells"], tile["cells"], strict=True):
            if a["type"] == mapper.RELAY and a["stage"] == 0:
                a["pins"]["E"] = b["pins"]["E"]
            self.assertEqual(a, b)

    def test_project_uses_shared_setup_and_hold(self):
        banks = [fit_banks.Bank(1200, -100, 300, 400, 85, {}),
                 fit_banks.Bank(600, 40, 300, 400, 85, {})]
        first = {"d0": (1200, -300), "d1": (1100, -100)}
        before = [{"d0": dict(setup=0, hold=200, lead=20),
                   "d1": dict(setup=100, hold=0, lead=20)},
                  {"out": dict(setup=0, hold=0, lead=20)}]
        after = deepcopy(before)
        after[0]["d0"].update(setup=150, hold=50)
        self.assertEqual(tile_opt.project(banks, first, before, after, 180), 1043)
        after[1]["out"]["setup"] = -100
        self.assertEqual(tile_opt.project(banks, first, before, after, 180), 1143)
        after[0]["d1"]["lead"] = -1
        self.assertIsNone(tile_opt.project(banks, first, before, after, 180))

    def test_training_only(self):
        with self.assertRaisesRegex(ValueError, "training directory"):
            tile_opt.training(Path("holdout/training"), {})


if __name__ == "__main__":
    unittest.main()
