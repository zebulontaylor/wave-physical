"""Check programmable clock preparation without a routed build or VCS."""

import unittest

from gate import check, integrated, programmable


SDF = """(DELAYFILE
 (TIMESCALE 1ns)
 (CELL
  (DELAY (ABSOLUTE
    (INTERCONNECT clk root/A (0.001000:0.001000:0.001000) (0.002000:0.002000:0.002000))
    (INTERCONNECT root/X a/CLK (0.003000:0.003000:0.003000) (0.004000:0.004000:0.004000))
    (INTERCONNECT root/X b/CLK (0.005000:0.005000:0.005000) (0.006000:0.006000:0.006000))
    (INTERCONNECT a/Q b/D (0.007000:0.007000:0.007000) (0.008000:0.008000:0.008000))
  ))
 )
 (CELL
  (CELLTYPE "sky130_fd_sc_hd__clkbuf_4")
  (INSTANCE root)
  (DELAY (ABSOLUTE
    (IOPATH A X (0.100000:0.100000:0.100000) (0.110000:0.110000:0.110000))
  ))
 )
 (CELL
  (INSTANCE a)
  (TIMINGCHECK
    (WIDTH (posedge CLK) (0.300000:0.300000:0.300000))
    (WIDTH (negedge CLK) (0.300000:0.300000:0.300000))
  )
 )
 (CELL
  (INSTANCE b)
  (TIMINGCHECK
    (WIDTH (posedge CLK) (0.300000:0.300000:0.300000))
    (WIDTH (negedge CLK) (0.300000:0.300000:0.300000))
  )
 )
)
"""


class ProgrammedClockTest(unittest.TestCase):
    info = dict(launches=["a"], captures=["b"])

    def test_positive_and_negative_phase(self):
        for launch, capture in ((400, 500), (500, 400)):
            offsets = dict(launch_rise_ps=launch, launch_fall_ps=launch + 20,
                           capture_rise_ps=capture, capture_fall_ps=capture - 10)
            sdf = programmable.shifted(SDF, self.info, offsets)
            self.assertIn("a/Q b/D (0.007000:0.007000:0.007000) (0.008000:0.008000:0.008000)", sdf)
            rising = check.clock_insertions(sdf, ["a", "b"])
            common = min(offsets.values())
            self.assertEqual(rising["a"] + 1000 * common, 104000 + 1000 * launch)
            self.assertEqual(rising["b"] + 1000 * common, 106000 + 1000 * capture)
            self.assertEqual(rising["b"] - 1000 * (capture - launch), rising["a"] + 2000)
            widths = programmable.pulse_widths(SDF, self.info, sdf, 1000, 20)
            self.assertEqual(widths["a"]["high_fs"], 532000)
            self.assertEqual(widths["b"]["low_fs"], 498000)
            self.assertEqual(widths["a"]["slack_fs"], 148000)
            with self.assertRaisesRegex(ValueError, "pulse width violation"):
                programmable.pulse_widths(SDF, self.info, sdf, 700, 20)

    def test_missing_clock_arc(self):
        delays = dict.fromkeys(programmable.EDGES, 0)
        with self.assertRaisesRegex(ValueError, "missing SDF clock leaf"):
            programmable.shifted(SDF.replace("b/CLK", "b/Q"), self.info, delays)
        with self.assertRaisesRegex(ValueError, "incomplete clock pulse checks"):
            programmable.pulse_widths(SDF.replace("(WIDTH (negedge", "(WIDTH (posedge"),
                                      self.info, SDF, 1000, 20)

    def test_selected_inverting_mux_path(self):
        # Two inversions preserve the clock polarity. The middle wire carries
        # the falling edge for a rising source edge, and vice versa.
        selects = "".join(f"(INTERCONNECT code[{i // 4}] wp_strobe_mux{i}/S (0.000000:0.000000:0.000000))\n"
                          for i in range(7))
        delay = "(0.010000:0.010000:0.010000) (0.020000:0.020000:0.020000)"
        sdf = "(TIMESCALE 1ns)\n" + selects
        sdf += f"(INTERCONNECT clk wp_strobe_mux0/A1 {delay})\n"
        sdf += f"(INTERCONNECT wp_strobe_mux0/Y wp_strobe_mux4/A0 {delay})\n"
        sdf += f"(INTERCONNECT wp_strobe_mux4/Y b/CLK {delay})\n"
        for i in range(7):
            pin = "A1" if i < 4 else "A0"
            sdf += f"\n (CELL\n  (INSTANCE wp_strobe_mux{i})\n  (IOPATH {pin} Y {delay})\n )"
        rise, fall = integrated.clock_insertions(sdf, ["b"], 1)
        self.assertEqual((rise["b"], fall["b"]), (70000, 80000))
        with self.assertRaisesRegex(ValueError, "missing selected path"):
            integrated.clock_insertions(sdf, ["b"], 0)

    def test_controller_must_match_scenario(self):
        point = dict(period_ps=1000, code=3, phase_ps=-100)
        table = dict(scenarios=dict(tt=dict(point=point)), entries=[dict(tag="tt", **point)])
        self.assertEqual(programmable.selected(table, ["tt"]), {"tt": point})
        table["entries"][0]["phase_ps"] = 100
        with self.assertRaisesRegex(ValueError, "controller entry disagrees"):
            programmable.selected(table, ["tt"])
        table["entries"] = []
        point["code"] = None
        with self.assertRaisesRegex(ValueError, "invalid period or phase"):
            programmable.selected(table, ["tt"])


if __name__ == "__main__":
    unittest.main()
