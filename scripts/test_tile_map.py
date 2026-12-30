from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from screen import PREFIX, digest, dump, inventory
from tile_map import KERNELS, replicate, synthesize_tile, transfer
from trial import apply_edits

TOP = "tiledcsa_wave"
KERNEL = KERNELS[TOP]


def fixture():
    # Opposite operand indices expose bit swaps and cross-dot connections.
    ports = {name: dict(direction="output" if name == "sum" else "input", bits=list(bits))
             for name, bits in (("clk", [2]), ("a", range(3, 19)), ("b", range(19, 35)),
                                ("sum", range(35, 45)))}
    cells = {}

    def flop(name, d, q):
        cells[name] = dict(type=PREFIX + "dfxtp_1", connections=dict(CLK=[2], D=[d], Q=[q]),
                           port_directions=dict(CLK="input", D="input", Q="output"))

    for i in range(32):
        flop(f"_in{i}", 3+i, 45+i)
    for i in range(10):
        cells[f"_xor{i}"] = dict(type=PREFIX + "xor2_1",
                                 connections=dict(A=[45+i], B=[76-i], X=[77+i]),
                                 port_directions=dict(A="input", B="input", X="output"))
        flop(f"_out{i}", 77+i, 35+i)
    return dict(cells=cells, ports=ports)


class TileMapTest(unittest.TestCase):
    def test_four_private_cones_with_shared_rows_and_columns(self):
        kernel = fixture()
        before = deepcopy(kernel)
        tile = replicate(kernel)
        self.assertEqual(kernel, before)
        self.assertEqual(tile, replicate(kernel))
        cells, ports = tile["cells"], tile["ports"]
        inputs = ports["rows"]["bits"] + ports["cols"]["bits"]
        launches = {}
        for cell in cells.values():
            pins = cell["connections"]
            if "D" in pins and pins["D"][0] in inputs:
                launches[pins["D"][0]] = pins["Q"][0]
        self.assertEqual(set(launches), set(inputs))
        self.assertEqual(len(set(launches.values())), 64)
        internal = set()
        for index in range(40):
            dot, bit = divmod(index, 10)
            r, c = divmod(dot, 2)
            name = f"d{r}{c}"
            pins = cells[f"{name}_xor{bit}"]["connections"]
            self.assertEqual(pins["A"], [launches[inputs[16*r + bit]]])
            self.assertEqual(pins["B"], [launches[inputs[32 + 16*c + 15 - bit]]])
            internal.add(pins["X"][0])
            output = cells[f"{name}_out{bit}"]["connections"]
            self.assertEqual(output["D"], pins["X"])
            self.assertEqual(output["Q"], [ports["sums"]["bits"][index]])
        self.assertEqual(len(internal), 40)
        self.assertTrue(internal.isdisjoint(launches.values()))
        with TemporaryDirectory() as tmp:
            dump(Path(tmp) / "mapped.json", {"modules": {TOP: tile}})
            captures, logic, clocks = inventory(Path(tmp), TOP, (64, 40, 0))
            self.assertEqual((len(captures), len(logic), len(clocks)), (40, 40, 104))

    def test_wrong_ports_and_bad_register_boundaries(self):
        kernel = fixture()
        kernel["ports"]["b"]["upto"] = 1
        with self.assertRaisesRegex(ValueError, "ports"):
            replicate(kernel)
        for cell, pin, bit in (("_in0", "CLK", 3), ("_in0", "D", 4), ("_in0", "Q", 46),
                               ("_out0", "D", 3), ("_out0", "D", 45),
                               ("_out0", "Q", 91), ("_xor0", "A", 3), ("_xor0", "A", "x")):
            with self.subTest(cell=cell, pin=pin, bit=bit), self.assertRaises(ValueError):
                kernel = fixture()
                kernel["cells"][cell]["connections"][pin] = [bit]
                replicate(kernel)
        kernel = fixture()
        del kernel["cells"]["_in0"]
        with self.assertRaisesRegex(ValueError, "incomplete"):
            replicate(kernel)

    def test_stale_mapping_is_rejected_before_yosys(self):
        with TemporaryDirectory() as tmp:
            rtl = Path(tmp) / "wave-array" / "rtl"
            rtl.mkdir(parents=True)
            (rtl / "dot4csa.sv").write_text("kernel")
            template = Path(tmp) / KERNEL
            trial = Path(tmp) / "route" / KERNEL
            template.mkdir()
            trial.mkdir(parents=True)
            for file in ("mapped.json", "mapped.v", "tt.lib"):
                (template / file).write_text(file)
            hashes = {path.name: digest(path) for path in template.iterdir()}
            dump(trial / "trial.json", dict(top=KERNEL, delay_cells=0, sha256=hashes))
            (template / "mapped.json").write_text("changed")
            with patch("tile_map.ROOT", Path(tmp) / "wave-physical"), self.assertRaisesRegex(
                    ValueError, "differs"):
                synthesize_tile(Path(tmp), TOP, template, template / "tt.lib")

    def test_compact_tile_requires_unedited_compact_kernel(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            trial = root / "route" / "dot4compact_wave"
            trial.mkdir(parents=True)
            for top, count in ((KERNEL, 0), ("dot4compact_wave", 1)):
                dump(trial / "trial.json", dict(top=top, delay_cells=count))
                with self.assertRaisesRegex(ValueError, "unmodified dot4compact_wave"):
                    synthesize_tile(root, "tiledcompact_wave", root / top, root / "tt.lib")

    def test_transfer_keeps_each_shared_segment_local_to_one_dot(self):
        kernel = fixture()
        kernel["cells"]["_xor1"]["connections"]["B"] = [45]
        tile = replicate(kernel)
        plan = dict(top=KERNEL, mapped_sha256="kernel", edits=[
            dict(sink="_xor0/A", also=["_xor1/B"], count=2, cell=PREFIX + "buf_1"),
            dict(sink="_xor0/A", count=1, cell=PREFIX + "dlygate4sd3_1")])
        original = deepcopy(plan)
        result = transfer(plan, "kernel", tile, "tile", launch_drive=2)
        self.assertEqual(original, plan)
        self.assertEqual(result["mapped_sha256"], "tile")
        self.assertEqual(result["top"], TOP)
        resized = [e for e in result["edits"] if "resize" in e]
        self.assertEqual(len(resized), 64)
        for edit in resized:
            self.assertIn("_in", edit["instance"])
            self.assertEqual(edit["resize"], PREFIX + "dfxtp_2")
        for i, prefix in enumerate(("d00", "d01", "d10", "d11")):
            shared, branch = result["edits"][64+2*i:66+2*i]
            self.assertEqual(shared["also"], [prefix + "_xor1/B"])
            self.assertEqual(shared["sink"], prefix + "_xor0/A")
            self.assertEqual(branch["sink"], shared["sink"])
            self.assertNotIn("also", branch)
        with self.assertRaisesRegex(ValueError, "does not match"):
            transfer(plan, "other", tile, "tile")
        with self.assertRaisesRegex(ValueError, "only delay"):
            transfer(dict(plan, edits=resized), "kernel", tile, "tile")
        modules = {TOP: tile, PREFIX+"buf_1": {}, PREFIX+"dlygate4sd3_1": {},
                   PREFIX+"dfxtp_2": {}}
        apply_edits(dict(modules=modules), result, TOP, "tile")
        self.assertEqual(len(tile["cells"]), 104 + 40 + 4 * 3)

    def test_midpoint_width_matches_tile_kind(self):
        for top, width in ((TOP, 60), ("tiledcompact_pipe", 0), ("tiledcompact_pipe", -4)):
            with self.assertRaisesRegex(ValueError, "midpoint"):
                synthesize_tile(None, top, None, None, midpoint_bits=width)
