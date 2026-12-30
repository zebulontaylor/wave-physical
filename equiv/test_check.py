"""Exercise the actual TT cell models and Yosys proof on small mapped edits."""

from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from check import check, PREFIX, TT


BASE = """module example(input clk, input a, input b, output y, output z);
  wire qa, qb, x;
  sky130_fd_sc_hd__dfxtp_1 a_reg (.CLK(clk), .D(a), .Q(qa));
  sky130_fd_sc_hd__dfxtp_1 b_reg (.CLK(clk), .D(b), .Q(qb));
  sky130_fd_sc_hd__xor2_1 parity (.A(qa), .B(qb), .X(x));
  sky130_fd_sc_hd__dfxtp_1 capture (.CLK(clk), .D(x), .Q(y));
  sky130_fd_sc_hd__dfxtp_1 copy (.CLK(clk), .D(qa), .Q(z));
endmodule
"""
EDITED = BASE.replace("wire qa", "wire t0, t1, qa").replace(
    "parity (.A(qa)", "parity (.A(t1)").replace("xor2_1", "xor2_2").replace(
    "endmodule", """  sky130_fd_sc_hd__dlygate4sd3_1 wp_delay_0_0 (.A(qa), .X(t0));
  sky130_fd_sc_hd__dlygate4sd3_1 wp_delay_0_1 (.A(t0), .X(t1));
endmodule""")


@unittest.skipUnless(os.getenv("SKY130HD"), "set SKY130HD to run the SKY130 equivalence tests")
class ProofTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        self.lib = Path(os.environ["SKY130HD"]) / TT
        self.base = folder / "base.v"
        self.base.write_text(BASE)
        self.edited = folder / "edited.v"
        self.plan = folder / "plan.json"
        self.plan.write_text(json.dumps({
            "top": "example", "mapped_sha256": sha256(BASE.encode()).hexdigest(),
            "edits": [{"sink": "parity/A", "cell": PREFIX + "dlygate4sd3_1", "count": 2},
                      {"instance": "parity", "resize": PREFIX + "xor2_2"}],
        }))

    def prove(self, text, plan=None, routed=False, launch_clock_stages=None):
        self.edited.write_text(text)
        return check("example", self.base, self.edited, self.lib, plan, routed, launch_clock_stages)

    def test_chain_and_resize(self):
        result = self.prove(EDITED, self.plan)
        self.assertTrue(result["equivalent"])
        self.assertEqual((result["registers"], result["output_bits"], result["edits"]), (4, 2, 2))

    def test_shared_prefix_and_tapped_chain(self):
        spec = json.loads(self.plan.read_text())
        delay, resize = spec["edits"]
        spec["edits"] = [dict(delay, also=["copy/D"]), resize]
        self.plan.write_text(json.dumps(spec))
        shared = EDITED.replace(".D(qa)", ".D(t1)")
        self.assertTrue(self.prove(shared, self.plan)["equivalent"])
        with self.assertRaisesRegex(ValueError, "driver at copy/D"):
            self.prove(EDITED, self.plan)

        first = dict(delay, count=1, also=["copy/D"])
        last = dict(delay, count=1)
        spec["edits"] = [first, last, resize]
        self.plan.write_text(json.dumps(spec))
        tapped = EDITED.replace(".D(qa)", ".D(t0)").replace("wp_delay_0_1", "wp_delay_1_0")
        self.assertTrue(self.prove(tapped, self.plan, routed=True)["equivalent"])
        with self.assertRaisesRegex(ValueError, "driver at copy/D"):
            self.prove(tapped.replace(".D(t0)", ".D(t1)"), self.plan, routed=True)

    def test_mixed_cells(self):
        spec = json.loads(self.plan.read_text())
        delay, resize = spec["edits"]
        stage = dict(delay, count=1)
        spec["edits"] = [stage, dict(stage, cell=PREFIX + "buf_1"), stage, resize]
        self.plan.write_text(json.dumps(spec))
        mixed = EDITED.replace("wire t0", "wire t2, t0").replace(".A(t1)", ".A(t2)").replace(
            "dlygate4sd3_1 wp_delay_0_1", "buf_1 wp_delay_1_0").replace(
            "endmodule", """  sky130_fd_sc_hd__dlygate4sd3_1 wp_delay_2_0 (.A(t1), .X(t2));
endmodule""")
        self.assertTrue(self.prove(mixed, self.plan)["equivalent"])
        with self.assertRaisesRegex(ValueError, "cell type at wp_delay_1_0"):
            self.prove(mixed.replace("buf_1", "dlygate4sd3_1"), self.plan)

    def test_reject_invalid_groups(self):
        spec = json.loads(self.plan.read_text())
        delay = spec["edits"][0]
        for edits, error in [
            ([dict(delay, also=["parity/A"])], "repeated data sink"),
            ([dict(delay, also=["copy/CLK"])], "invalid or repeated data sink"),
            ([dict(delay, also=["parity/B"])], "one shared driver"),
            ([delay, dict(delay, also=["copy/D"])], "one shared driver"),
            ([delay, delay], "duplicate delay group"),
        ]:
            with self.subTest(edits=edits), self.assertRaisesRegex(ValueError, error):
                self.plan.write_text(json.dumps(dict(spec, edits=edits)))
                self.prove(EDITED, self.plan)

    def test_clock_tree(self):
        routed = EDITED.replace("wire t0", "wire leaf, t0").replace(".CLK(clk)", ".CLK(leaf)")
        routed = routed.replace("endmodule", """  sky130_fd_sc_hd__clkbuf_4 root (.A(clk), .X(leaf));
  sky130_fd_sc_hd__clkinv_1 clkload0 (.A(leaf));
  sky130_fd_sc_hd__diode_2 diode (.DIODE(x));
endmodule""")
        self.assertTrue(self.prove(routed, self.plan, routed=True)["equivalent"])
        with self.assertRaisesRegex(ValueError, "driver at copy/D"):
            self.prove(routed.replace(".D(qa)", ".D(t1)"), self.plan, routed=True)
        with self.assertRaisesRegex(ValueError, "unexpected routed addition"):
            self.prove(routed.replace("clkload0 (.A(leaf)", "clkload0 (.A(t1)"),
                       self.plan, routed=True)

    def test_clock_roots_remain_distinct(self):
        base = BASE.replace("input clk,", "input ref_clk, input tile_clk,").replace(
            ".CLK(clk)", ".CLK(ref_clk)", 2).replace(".CLK(clk)", ".CLK(tile_clk)")
        self.base.write_text(base)
        routed = base.replace("wire qa", "wire r0, r1, t, qa").replace(
            ".CLK(ref_clk)", ".CLK(r1)").replace(".CLK(tile_clk)", ".CLK(t)").replace(
            "endmodule", """  sky130_fd_sc_hd__clkbuf_4 ref0 (.A(ref_clk), .X(r0));
  sky130_fd_sc_hd__clkbuf_4 ref1 (.A(r0), .X(r1));
  sky130_fd_sc_hd__clkbuf_4 tile (.A(tile_clk), .X(t));
endmodule""")
        self.assertTrue(self.prove(routed, routed=True)["equivalent"])
        with self.assertRaisesRegex(ValueError, "capture.CLK"):
            self.prove(routed.replace(".CLK(t)", ".CLK(r1)", 1), routed=True)

    def test_intentional_launch_delay(self):
        routed = BASE.replace("wire qa", "wire t0, t1, leaf, qa").replace(
            ".CLK(clk)", ".CLK(t1)", 2).replace(
            "endmodule", """  sky130_fd_sc_hd__clkbuf_1 wp_launch_delay_0 (.A(clk), .X(t0));
  sky130_fd_sc_hd__clkbuf_4 branch (.A(t0), .X(leaf));
  sky130_fd_sc_hd__clkbuf_1 wp_launch_delay_1 (.A(leaf), .X(t1));
endmodule""")
        options = dict(routed=True, launch_clock_stages=2)
        self.assertTrue(self.prove(routed, **options)["equivalent"])
        with self.assertRaisesRegex(ValueError, "inventory"):
            self.prove(routed, routed=True, launch_clock_stages=1)
        for bad in (routed.replace(".CLK(t1)", ".CLK(leaf)", 1),
                    routed.replace(".CLK(clk)", ".CLK(t1)", 1),
                    routed.replace("delay_0", "delay_tmp").replace("delay_1", "delay_0")
                          .replace("delay_tmp", "delay_1")):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "wrong launch clock"):
                self.prove(bad, **options)

    def test_counterexamples(self):
        for changed, expected in [
            (EDITED.replace("(.A(qa), .X(t0)", "(.A(qb), .X(t0)"), "capture.D"),
            (EDITED.replace("xor2_2", "and2_1"), "capture.D"),
            (BASE.replace(".D(a)", ".D(b)"), "a_reg.D"),
            (BASE.replace(".CLK(clk)", ".CLK(a)", 1), "a_reg.CLK"),
            (BASE.replace(".Q(z)", ".Q(tmp)").replace(".Q(y)", ".Q(z)").replace(".Q(tmp)", ".Q(y)"), "y"),
        ]:
            with self.subTest(pin=expected), self.assertRaisesRegex(ValueError, "SAT counterexample") as cm:
                self.prove(changed)
            self.assertIn(expected, str(cm.exception))

    def test_logic_preserving_plan_mismatches(self):
        for changed, error in [
            (EDITED.replace(".D(qa)", ".D(t1)"), "driver at copy/D"),
            (EDITED.replace(".A(t1)", ".A(t0)"), "driver at parity/A"),
            (EDITED.replace("xor2_2", "xor2_1"), "cell type at parity"),
        ]:
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                self.prove(changed, self.plan)

    def test_stale_plan(self):
        self.base.write_text(BASE + "\n")
        with self.assertRaisesRegex(ValueError, "mapped_sha256"):
            self.prove(EDITED, self.plan)

    def test_invalid_netlists(self):
        for changed in (BASE.replace(".D(a)", ".D(1'bx)"),
                        BASE.replace("xor2_1", "unknown_1"),
                        BASE.replace(".Q(qa)", ".Q(qb)"),
                        BASE.replace("a_reg", "different_reg")):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                self.prove(changed)
