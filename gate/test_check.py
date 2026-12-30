from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from check import check, check_launches, check_pin, reference


class GateTest(unittest.TestCase):
    def test_packed_answers(self):
        self.assertEqual(reference("parity_wave", 1 << 63), 1)
        self.assertEqual(reference("parity_wave", (1 << 64) - 1), 0)
        self.assertEqual(reference("small_hd_wave", 0b111_011_001_000), 0b11_10_01_00)
        for top in ("dot4_wave", "dot4csa_wave", "dot4compact_wave", "dot4_pipe", "dot4cut_pipe"):
            self.assertEqual(reference(top, 0xffffffff), 900)
            self.assertEqual(reference(top, 0x4321_1234), 20)
        for top in ("tiled_wave", "tiledcsa_wave", "tiledcompact_wave", "tiledcompact_pipe"):
            self.assertEqual(reference(top, 0x0043_0021_0010_0001),
                             1 | (3 << 10) | (2 << 20) | (4 << 30))
            self.assertEqual(reference(top, (1 << 64) - 1),
                             sum(900 << i for i in (0, 10, 20, 30)))

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        pins = [f"q{i}" for i in range(8)]
        sdf = ('(TIMESCALE 1ns)\n'
               '(INTERCONNECT clk root/A (0.000100:0.000150:0.000200))\n'
               '(CELLTYPE "sky130_fd_sc_hd__clkbuf_4") (INSTANCE root)\n'
               '(DELAY (ABSOLUTE (IOPATH A X (0.080000:0.085000:0.090000))))\n')
        sdf += "".join(f"(INTERCONNECT root/X {name}/CLK (0.000000:0.000000:0.00980{i}))\n"
                       for i, name in enumerate(pins))
        self.write("tt.sdf", sdf)
        coverage = dict(flops=32, cell_arcs=80, conditional_arcs=48, wires=120,
                        sdf_sha256=sha256(sdf.encode()).hexdigest())
        manifest = dict(top="small_hd_wave", words=2, seed="0xa", captures=pins,
                        launches=[f"r{i}" for i in range(24)], annotation=dict(tt=coverage))
        rows = [dict(name=f"{pin}/D:{edge}", early_ps=1200, late_ps=1600,
                     setup_ps=60, hold_ps=-45) for pin in pins for edge in ("rise", "fall")]
        timing = dict(uncertainty_ps=20, corners=[dict(name="tt_025C", endpoints=rows)])
        self.write("manifest.json", json.dumps(manifest))
        self.write("timing.json", json.dumps(timing))
        self.write("cases.json", '[["tt", 1000, 2]]')
        self.write("compile_tt.log", "Total errors: 0\nTotal warnings: 0\n")
        self.write("tt_1000_stimulus.log", "W 1000 0 000000 00\nW 50601000 1 fff000 ff\n")
        for bit in range(8):
            self.write(f"tt_1000_bit{bit}_events.log",
                       f"D 51800000 0\nC {52101000+bit} 0 0\nD 52800000 1\n"
                       f"C {53101000+bit} 1 1\nE {54001000+bit}\n")

    def write(self, path, text):
        (self.root / path).write_text(text)

    def result(self):
        return check(self.root, self.root)["tt_1000"]

    def test_skew_and_clamped_hold(self):
        result = self.result()
        self.assertTrue(result["passed"])
        self.assertEqual(len(result["pins"]), 8)
        self.assertEqual(result["pins"]["q7/D"]["insertion_fs"], 100007)
        self.assertEqual(result["pins"]["q7/D"]["margins_fs"]["1"], [80000, 0])
        self.assertEqual(len(result["sha256"]), 3)

    def test_whole_period_slip_on_one_pin(self):
        self.write("tt_1000_bit7_events.log",
                   "D 52800000 0\nC 53101007 0 0\nD 53800000 1\nC 54101007 1 1\nE 55001007\n")
        result = self.result()
        self.assertFalse(result["passed"])
        self.assertIn("differs from SDF", result["pins"]["q7/D"]["error"])

    def test_calibrated_source_start(self):
        args = (self.root / "tt_1000_bit0_events.log", 0, [1000, 50601000], [0, 1],
                1000, 2, {"0": [0, 0], "1": [0, 0]}, 101000)
        pin = check_pin(*args, first_source_fs=50000000)
        self.assertEqual(pin["insertion_fs"], 101000)
        with self.assertRaisesRegex(ValueError, "differs from SDF"):
            check_pin(*args)

    def test_every_launch_monitor_accounts_for_all_edges(self):
        args = (["a", "b"], 3, 5000, {"a": 10, "b": 42}, 200000)
        lines = ["LAUNCH 0 200010 210010 3", "LAUNCH 1 200042 210042 3"]
        check_launches(lines, *args)
        for wrong in (lines[:1], lines + lines, [lines[0], "LAUNCH 1 205042 215042 3"],
                      [lines[0], "LAUNCH 1 200042 210042 2"], [lines[0], "LAUNCH 1 200042 210044 3"]):
            with self.subTest(log=wrong), self.assertRaises(ValueError):
                check_launches(wrong, *args)

    def test_registered_baseline(self):
        manifest = json.loads((self.root / "manifest.json").read_text())
        manifest.update(top="small_hd_pipe", middles=[f"m{i}" for i in range(12)])
        manifest["annotation"]["tt"]["flops"] = 44
        self.write("manifest.json", json.dumps(manifest))
        self.assertFalse(self.result()["passed"])
        timing = json.loads((self.root / "timing.json").read_text())
        rows = timing["corners"][0]["endpoints"]
        rows.extend(dict(rows[0], name=f"{pin}/D:{edge}") for pin in manifest["middles"]
                    for edge in ("rise", "fall"))
        self.write("timing.json", json.dumps(timing))
        self.assertTrue(self.result()["passed"])
        manifest["annotation"]["tt"]["flops"] = 32
        self.write("manifest.json", json.dumps(manifest))
        self.assertFalse(self.result()["passed"])

    def test_fatal_before_trace_end(self):
        self.write("tt_1000.log", "Launch 1 output 6 Q=0 expected=1 on edge 3 at 53101006 fs\n")
        self.write("tt_1000_stimulus.log", "W 1000 0 000000 00\n")
        result = self.result()
        self.assertFalse(result["passed"])
        self.assertEqual(result["first_bad_launch"]["index"], 1)
        self.assertIn("Q=0", result["first_bad_launch"]["reason"])

    def test_stale_staged_sdf(self):
        manifest = json.loads((self.root / "manifest.json").read_text())
        hashes = self.result()["sha256"]
        staged = {name: "b"*64 for name in ("cells.v", "routed.v", "gate_tb.sv")}
        manifest["sha256"] = {**staged, "timing.json": hashes["timing.json"]}
        self.write("manifest.json", json.dumps(manifest))
        staged["cases.json"] = hashes["cases.json"]
        staged["tt.sdf"] = "c"*64
        self.write("inputs.sha256", "".join(f"{h}  build/gate/test/{n}\n" for n, h in staged.items()))
        with self.assertRaisesRegex(ValueError, "tt.sdf"):
            self.result()

    def test_earliest_bad_launch_across_pins(self):
        self.write("tt_1000_bit0_events.log",
                   "D 51800000 0\nC 52101000 0 0\nC 53101000 1 0\nE 54001000\n")
        self.write("tt_1000_bit7_events.log",
                   "D 51800000 0\nD 52101000 1\nD 52101001 0\nC 52101007 0 0\n"
                   "D 52800000 1\nC 53101007 1 1\nE 54001007\n")
        result = self.result()
        self.assertFalse(result["passed"])
        self.assertIn("C gives 0", result["pins"]["q0/D"]["error"])
        self.assertEqual(result["first_bad_launch"]["index"], 0)
        self.assertEqual(result["first_bad_launch"]["pin"], "q7/D")

    def test_rejections(self):
        for path, old, new in (
                ("tt_1000_stimulus.log", "fff000 ff", "fff000 fe"),
                ("tt_1000_stimulus.log", "fff000 ff", "1fff000 ff"),
                ("tt_1000_stimulus.log", "50601000", "50601001"),
                ("tt_1000_bit1_events.log", "1 1", "1 0"),
                ("tt_1000_bit2_events.log", "54001002", "54001001"),
                ("tt_1000_bit3_events.log", "1 1", "0 1"),
                ("tt_1000_bit4_events.log", "52800000 1", "52800000 x"),
                ("compile_tt.log", "warnings: 0", "warnings: 1"),
                ("tt.sdf", "0.000200", "0.000300"),
                ("cases.json", "1000, 2", "1000, 1")):
            with self.subTest(path=path, old=old, new=new):
                original = (self.root / path).read_text()
                self.write(path, original.replace(old, new))
                self.assertFalse(self.result()["passed"])
                self.write(path, original)
