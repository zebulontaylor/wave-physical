import unittest

from launch import margins, requirements


RAW = """(DELAYFILE
 (CELL
    (INTERCONNECT rows[0] start/D (0.0:0.0:0.002000) (0.0:0.0:0.004000))
 )
 (CELL
  (INSTANCE start)
  (TIMINGCHECK
    (HOLD (posedge D) (posedge CLK) (0.0:0.0:-0.030000))
    (HOLD (negedge D) (posedge CLK) (0.0:0.0:0.007000))
    (SETUP (posedge D) (posedge CLK) (0.0:0.0:0.025000))
    (SETUP (negedge D) (posedge CLK) (0.0:0.0:0.035000))
  )
 )
)
"""


class LaunchTest(unittest.TestCase):
    def evaluate(self, skew_fs, jitter=0, drift=0):
        return margins(requirements(RAW, ["start"]), {"start": 300000 + skew_fs, "q": 300000},
                       "q", 1000, 20, jitter, drift)

    def test_skew_moves_hold_and_setup_in_opposite_directions(self):
        result = self.evaluate(420000)
        self.assertTrue(result["passed"])
        self.assertEqual(result["checked_edges"], 2)
        self.assertEqual(result["worst"]["setup"]["setup_slack_fs"], 861000)
        self.assertEqual(result["worst"]["hold"]["hold_slack_fs"], 57000)
        self.assertFalse(self.evaluate(477000)["passed"])
        self.assertFalse(self.evaluate(-450000)["passed"])

    def test_half_period_jitter_and_drift(self):
        self.assertTrue(self.evaluate(472000)["passed"])
        guarded = self.evaluate(472000, 5, 1000)
        self.assertEqual(guarded["worst"]["hold"]["hold_slack_fs"], -1000)
        self.assertFalse(guarded["passed"])

    def test_negative_hold_cannot_permit_next_word_before_edge(self):
        # Both cell holds are less than minus the uncertainty. A drive
        # arriving exactly on the clock edge still has no valid ordering.
        text = RAW.replace("0.007000", "-0.040000")
        result = margins(requirements(text, ["start"]), {"start": 502000, "q": 0},
                         "q", 1000, 20, 0, 0)
        self.assertEqual(result["worst"]["hold"]["hold_slack_fs"], 0)
        self.assertFalse(result["passed"])

    def test_coverage(self):
        for text in (RAW.replace("rows[0] start/D", "rows[0] other/D"),
                     RAW.replace("0.002000", "-0.002000"),
                     RAW.replace("HOLD (negedge", "HOLD (posedge"),
                     RAW.replace("SETUP (posedge", "SETUP (negedge")):
            with self.assertRaises(ValueError):
                requirements(text, ["start"])
        with self.assertRaises(ValueError):
            requirements(RAW, ["start", "missing"])


if __name__ == "__main__":
    unittest.main()
