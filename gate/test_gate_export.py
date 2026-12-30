"""Exercise the coverage checks with a two-register, one-gate routed netlist."""

from pathlib import Path
import runpy
import unittest

# The layout driver in ../scripts has the same filename.
trial = runpy.run_path(str(Path(__file__).with_name("trial.py")))
inventory = trial["inventory"]
delays = trial["delays"]

NETLIST = """sky130_fd_sc_hd__dfxtp_1 start (.CLK(clk), .D(data[0]), .Q(mid));
 sky130_fd_sc_hd__xor2_1 gate0 (.A(mid), .B(data[1]), .X(next));
 sky130_fd_sc_hd__dfxtp_1 dest (.CLK(clk), .D(next), .Q(result));"""
MODELS = """module sky130_fd_sc_hd__dfxtp_1(input CLK, D, output Q);
    specify
        (posedge CLK => (Q : D)) = (1, 1);
    endspecify
endmodule
module sky130_fd_sc_hd__xor2_1(input A, B, output X);
    specify
        if (B == 1'b0) (A => X) = (1, 1);
        if (B == 1'b1) (A => X) = (1, 1);
        if (A == 1'b0) (B => X) = (1, 1);
        if (A == 1'b1) (B => X) = (1, 1);
    endspecify
endmodule"""
FLOP = """ (CELL
  (CELLTYPE "sky130_fd_sc_hd__dfxtp_1")
  (INSTANCE {})
  (DELAY (ABSOLUTE (IOPATH CLK Q (1) (1))))
  (TIMINGCHECK
    (HOLD (posedge D) (posedge CLK) (0))
  )
 )
"""
RAW = """(DELAYFILE
 (CELL
  (DELAY (ABSOLUTE
    (INTERCONNECT clk start/CLK (0))
    (INTERCONNECT clk dest/CLK (0))
    (INTERCONNECT data[0] start/D (0))
    (INTERCONNECT start/Q gate0/A (0))
    (INTERCONNECT data[1] gate0/B (0))
    (INTERCONNECT gate0/X dest/D (0))
    (INTERCONNECT dest/Q result (0))
  ))
 )
 (CELL
  (CELLTYPE "sky130_fd_sc_hd__xor2_1")
  (INSTANCE gate0)
  (DELAY (ABSOLUTE
    (COND B == 1'b0
     (IOPATH A X (1) (1)))
    (COND B == 1'b1
     (IOPATH A X (2) (2)))
    (COND A == 1'b0
     (IOPATH B X (3) (3)))
    (COND A == 1'b1
     (IOPATH B X (4) (4)))
  ))
 )
""" + FLOP.format("start") + FLOP.format("dest") + ")\n"


class ExportTest(unittest.TestCase):
    def test_propagation_only(self):
        sdf, counts = delays(RAW, inventory(NETLIST), ["dest"], MODELS)
        self.assertEqual(counts, dict(cell_arcs=6, conditional_arcs=4, flops=2, wires=6))
        self.assertNotIn("TIMINGCHECK", sdf)
        self.assertNotIn("INTERCONNECT dest/Q", sdf)
        self.assertEqual(sdf.count("IOPATH (posedge CLK) Q"), 2)

    def test_duplicate_or_misdirected_arc(self):
        for old, new in [
            ("B == 1'b1", "B == 1'b0"),
            ("IOPATH A X", "IOPATH A Y"),
            ("IOPATH CLK Q", "IOPATH D Q"),
            ("start/Q gate0/A", "dest/Q gate0/A"),
            ("gate0/A", "gate0/B"),
            ("dest/Q result", "dest/Q unrelated"),
            ("INSTANCE gate0", "INSTANCE start"),
        ]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                delays(RAW.replace(old, new), inventory(NETLIST), ["dest"], MODELS)

    def test_duplicate_port_or_instance(self):
        for text in (NETLIST.replace(".A(mid)", ".B(mid)"), NETLIST.replace("dest", "start")):
            with self.assertRaises(ValueError):
                inventory(text)

    def test_negative_path_only_on_open_clock_dummy(self):
        model = MODELS + """
module sky130_fd_sc_hd__inv_6(input A, output Y);
    specify
        (A => Y) = (1, 1);
    endspecify
endmodule"""
        raw = RAW.replace("    (INTERCONNECT clk start", """    (INTERCONNECT clk clkload1/A (0))
    (INTERCONNECT clk start""")[:-2] + """ (CELL
  (CELLTYPE "sky130_fd_sc_hd__inv_6")
  (INSTANCE clkload1)
  (DELAY (ABSOLUTE (IOPATH A Y (1) (-0.002))))
 )
)
"""
        netlist = NETLIST + "\n sky130_fd_sc_hd__inv_6 clkload1 (.A(clk));"
        sdf, counts = delays(raw, inventory(netlist), ["dest"], model)
        self.assertEqual(counts["omitted_open_outputs"], ["clkload1/Y"])
        self.assertIn("INTERCONNECT clk clkload1/A", sdf)
        self.assertNotIn("INSTANCE clkload1", sdf)
        self.assertEqual(sdf.count("("), sdf.count(")"))
        connected = inventory(netlist.replace("(.A(clk));", "(.A(clk), .Y(net));"))
        with self.assertRaisesRegex(ValueError, "negative delay"):
            delays(raw, connected, ["dest"], model)
