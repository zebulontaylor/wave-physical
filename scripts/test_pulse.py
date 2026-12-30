from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from pulse import check_pulses


HEADER = """    Required Actual
Pin Width Width Slack
---------------------"""
HIGH = "_579_/CLK (high) 0.3575414 4.9815397 4.6239982 (MET)"
LOW = "_579_/CLK (low) 0.3218939 5.0184608 4.6965671 (MET)"


class PulseTest(unittest.TestCase):
    def read_pulses(self, rows, expected=None, uncertainty=20, *, derated=False):
        with TemporaryDirectory() as tmp:
            report = Path(tmp) / "pulse.rpt"
            report.write_text("\n".join([HEADER, *rows]) + "\n")
            return check_pulses(report, expected if expected is not None else {"_579_/CLK"},
                                uncertainty, derated=derated)

    def test_derated_widths_can_sum_to_less_than_the_reference(self):
        short = "_579_/CLK (high) 0.3575414 4.9715397 4.6139982 (MET)"
        long = "_579_/CLK (high) 0.3575414 4.9915397 4.6339982 (MET)"
        with self.assertRaisesRegex(ValueError, "period"):
            self.read_pulses([short, LOW])
        self.assertEqual(self.read_pulses([short, LOW], derated=True)["min_period_ps"], 813)
        with self.assertRaisesRegex(ValueError, "period"):
            self.read_pulses([long, LOW], derated=True)

    def test_propagated_clock_and_rounding(self):
        result = self.read_pulses([HIGH, LOW])
        self.assertEqual(result["min_period_ps"], 793)
        self.assertEqual(result["limiting_pin"], "_579_/CLK")
        self.assertEqual(result["polarity"], "high")
        self.assertEqual(result["checks"], 2)
        self.assertEqual(result["slack_ps"], 4623.9982)

    def test_low_pulse_can_limit_period_at_another_pin(self):
        rows = [HIGH, LOW, "b/CLK (low) 0.4000000 4.9800000 4.5800000 (MET)",
                "b/CLK (high) 0.4000000 5.0200000 4.6200000 (MET)"]
        result = self.read_pulses(rows, {"_579_/CLK", "b/CLK"}, uncertainty=0)
        self.assertEqual(result["min_period_ps"], 840)
        self.assertEqual(result["limiting_pin"], "b/CLK")
        self.assertEqual(result["polarity"], "low")

    def test_violated_reference_width(self):
        rows = ["_579_/CLK (high) 5.0000000 4.9815397 -0.0184603 (VIOLATED)", LOW]
        self.assertEqual(self.read_pulses(rows)["min_period_ps"], 10077)

    def test_incomplete_duplicate_and_unknown_pins(self):
        for rows in ([], [HIGH], [LOW], [HIGH, LOW, HIGH], [HIGH, LOW.replace("579", "580")]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.read_pulses(rows)
        with self.assertRaisesRegex(ValueError, "missing b/CLK"):
            self.read_pulses([HIGH, LOW], {"_579_/CLK", "b/CLK"})

    def test_invalid_report(self):
        for high in (HIGH.replace("4.6239982", "4.1239982"), HIGH.replace("4.6239982", "NaN"),
                     HIGH.replace("(MET)", "(VIOLATED)"), HIGH.replace("high", "rise"),
                     "_579_/CLK (high) 0.2000000 4.1000000 3.9000000 (MET)"):
            with self.subTest(high=high), self.assertRaises(ValueError):
                self.read_pulses([high, LOW])
