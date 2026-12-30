"""Exercise custom gate exports without a simulator or physical build."""

import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import check

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gate import custom, trial


class CustomTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name)
        self.manifest = self.folder / "frontend.json"
        self.vectors = self.folder / "words.txt"
        self.top = "example_wave"
        self.design = dict(top=self.top, clock="clk", launch=["a", "b"], capture=["low", "high"])
        self.headers = "launch a:1 b:2\ncapture low:1 high:2\n"
        self.rows = "0 1\n7 2\n" * 5000
        self.manifest.write_text(json.dumps(self.design))
        self.vectors.write_text(self.headers + self.rows)
        ports = """module example_wave (a, b, clk, high, low);
 input clk;
 input a;
 input [1:0] b;
 output low;
 output [1:0] high;
"""
        connections = [("a", "n0"), ("b[0]", "n1"), ("b[1]", "n2"),
                       ("x0", "low"), ("x1", "high[0]"), ("x2", "high[1]")]
        instances = [f" sky130_fd_sc_hd__dfxtp_1 f{i} (.D({d}), .Q({q}), .CLK(clk));\n"
                     for i, (d, q) in enumerate(connections)]
        self.netlist = ports + "".join(reversed(instances)) + "endmodule\n"

    def export(self):
        spec, packed = custom.read(self.top, self.manifest, self.vectors)
        (self.folder / "vectors.hex").write_bytes(packed)
        (self.folder / "routed.v").write_text(self.netlist)
        info = trial.interface(self.top, trial.inventory(self.netlist), spec)
        info["sha256"] = {name: trial.digest(self.folder / name) for name in ("vectors.hex", "routed.v")}
        return info

    def test_unaligned_words_and_scalar_ports(self):
        info = self.export()
        self.assertEqual(info["launches"], ["f0", "f1", "f2"])
        self.assertEqual(info["captures"], ["f3", "f4", "f5"])
        self.assertEqual(info["custom"]["manifest_sha256"], trial.digest(self.manifest))
        self.assertEqual(info["custom"]["vectors_sha256"], trial.digest(self.vectors))
        self.assertEqual((self.folder / "vectors.hex").read_bytes(), b"08\n17\n" * 5000)
        counts, vectors = check.banks(self.folder, info)
        self.assertEqual(counts, (3, 0, 3))
        self.assertEqual(vectors, [(0, 1), (7, 2)] * 5000)
        source = trial.bench("custom_test", info)
        self.assertIn(".a(data[0 +: 1]), .b(data[1 +: 2])", source)
        self.assertIn(".low(result[0 +: 1]), .high(result[1 +: 2])", source)
        self.assertIn('$readmemh("../gate/custom_test/vectors.hex", vectors);', source)
        self.assertNotIn("reference(", source)

    def test_limits(self):
        for n in [1, 64]:
            self.manifest.write_text(json.dumps(dict(self.design, launch=["x"], capture=["y"])))
            mask = (1 << n) - 1
            self.vectors.write_text(f"launch x:{n}\ncapture y:{n}\n" + f"0 0\n{mask:x} {mask:x}\n" * 5000)
            spec, data = custom.read(self.top, self.manifest, self.vectors)
            self.assertEqual(custom.widths(spec), (n, n))
            self.assertEqual(int(data.splitlines()[1], 16), (1 << (2*n)) - 1)
        with self.assertRaisesRegex(ValueError, "64 launch bits"):
            custom.widths(dict(launch=[["x", 65]], capture=[["y", 1]]))

    @unittest.skipUnless(shutil.which("yosys"), "requires Yosys")
    def test_check_rtl_before_routing(self):
        rtl = self.folder / "example.sv"
        module = """module example_wave(input clk, a, input [1:0] b,
                       output reg low, output reg [1:0] high);
    reg x;
    reg [1:0] y;
    always @(posedge clk) begin
        x <= a;
        y <= b;
        low <= ^{x, y};
        high <= y & {2{x}};
    end
endmodule
"""
        rtl.write_text(module)
        self.vectors.write_text(self.headers + "0 0\n7 7\n" * 5000)
        spec, report = custom.validate_inputs([rtl], self.manifest, self.vectors)
        self.assertEqual(custom.widths(spec), (3, 3))
        self.assertEqual(set(report["launch"]), {"a", "b[0]", "b[1]"})
        for change in ("input [2:0] b", "input [0:1] b", "input [1:0] b, input extra"):
            rtl.write_text(module.replace("input [1:0] b", change))
            with self.subTest(change=change), self.assertRaises(ValueError):
                custom.validate_inputs([rtl], self.manifest, self.vectors)

    def test_reject_bad_port_contract(self):
        info = self.export()
        for changes in [dict(clock="other"), dict(top="example_pipe"), dict(launch=["b", "a"]),
                        dict(capture=["low", "low"]), dict(launch=['a); $finish;', "b"])]:
            self.manifest.write_text(json.dumps(dict(self.design, **changes)))
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                custom.read(self.top, self.manifest, self.vectors)
        for old, new in [("[1:0]", "[0:1]"), ("input a", "output a"),
                         ("b, clk", "b, reset, clk"), ("example_wave", "different_wave")]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                custom.check_ports(self.top, info["custom"], self.netlist.replace(old, new))

    def test_reject_bad_words(self):
        for rows in [self.rows[:-4], self.rows + "0 1\n", "0 0\n" * 10000, "0 0\n" * 9999 + "7 7\n",
                     *[bad + "\n" + self.rows[4:] for bad in
                       ("-1 1", "0 x", "8 1", "0 8", "0 0", "0 1 //", "@1 1", "0 1; $finish;")]]:
            self.vectors.write_text(self.headers + rows)
            with self.subTest(start=rows[:12], lines=len(rows)), self.assertRaises(ValueError):
                custom.read(self.top, self.manifest, self.vectors)

    def test_reject_stale_export(self):
        info = self.export()
        for bank in ("launches", "captures"):
            with self.subTest(bank=bank), self.assertRaisesRegex(ValueError, "routed banks"):
                check.banks(self.folder, {**info, bank: info[bank][::-1]})
        path = self.folder / "vectors.hex"
        path.write_bytes(path.read_bytes().replace(b"08", b"88", 1))
        with self.assertRaisesRegex(ValueError, "differs"):
            check.banks(self.folder, info)
        info["sha256"]["vectors.hex"] = trial.digest(path)
        with self.assertRaisesRegex(ValueError, "padding"):
            check.banks(self.folder, info)

    def test_preflight_requires_a_directional_threshold(self):
        diagnostic = dict(branches=[dict(source="xor/X", sink="out/D")])
        with patch("inertial.quiet.report", return_value=diagnostic):
            with self.assertRaisesRegex(ValueError, "no combinational gate-to-gate arc"):
                trial.directional_limits(self.folder, dict(annotation={"tt": {}}))

    def test_independent_log_check(self):
        vectors = [(0, 1), (7, 2), (0, 1), (0, 1)]
        manifest = dict(top=self.top, words=len(vectors), captures=[])
        text = "".join(f"W {1000 + 10000*i} {i} {data:x} {answer:x}\n"
                       for i, (data, answer) in enumerate(vectors))
        marker = "PASS gate_tb period_ps=10 expect_cycles=2 checked=4 other_epoch_mismatches=2\n"

        def inspect(log, stimulus):
            (self.folder / "tt.log").write_text(log)
            (self.folder / "tt_stimulus.log").write_text(stimulus)
            result = dict(pins={})
            check.check_case(self.folder, "tt", 10, 2, manifest, {}, 20, {}, result, vectors=vectors)
            return result

        self.assertEqual(inspect(marker, text)["other_epoch_mismatches"], 2)
        with self.assertRaisesRegex(ValueError, "other launch index"):
            inspect(marker.replace("mismatches=2", "mismatches=1"), text)
        for change in ["6 2", "7 3", "6 3"]:
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "launch 1"):
                inspect(marker, text.replace("7 2", change))
