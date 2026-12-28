from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from screen import check_annotation, endpoints, internals


HEADER = "pin\tsense\tedge\tlaunch\tarrival_ps\tcapture_latency_ps\tmargin_ps\tslack_ps"
PATHS = [
    "r/D\tmin\trise\ta/Q\t110.4\t30.1\t-15.4\t95.7",
    "r/D\tmin\tfall\tb/Q\t140.7\t30.1\t-2.1\t112.7",
    "r/D\tmax\trise\tc/Q\t505.7\t55.2\t2.7\t9546.8",
    "r/D\tmax\tfall\td/Q\t477.3\t55.2\t9.8\t9568.1",
]


class ScreenTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.report = Path(tmp.name) / "report"

    def read_paths(self, rows):
        self.report.write_text("\n".join([HEADER, *rows]) + "\n")
        return endpoints(self.report, {"r/D"})

    def test_paired_edges_and_signed_rounding(self):
        # The earliest and latest arrivals are rising edges. The largest
        # hold and setup checks belong to different, falling transitions.
        self.assertEqual(self.read_paths(PATHS), [
            dict(name="r/D:rise", early_ps=80, late_ps=451, setup_ps=3, hold_ps=-15),
            dict(name="r/D:fall", early_ps=110, late_ps=423, setup_ps=10, hold_ps=-2),
        ])

    def test_incomplete_or_duplicate_paths(self):
        for bad in ([], PATHS[:-1], PATHS + PATHS[:1]):
            with self.subTest(rows=bad), self.assertRaises(ValueError):
                self.read_paths(bad)

    def test_slack_disagreement(self):
        with self.assertRaisesRegex(ValueError, "slack mismatch"):
            self.read_paths([PATHS[0].replace("95.7", "91"), *PATHS[1:]])

    def test_internal_wave_separation_across_edges(self):
        self.report.write_text("g/X\t0.1062\t0.1107\t0.2390\t0.2918\n")
        self.assertEqual(internals(self.report, {"g/X"}, 20), [
            dict(name="g/X", early_ps=106, late_ps=292, guard_ps=20)
        ])
        with self.assertRaisesRegex(ValueError, "missing internal"):
            internals(self.report, {"g/X", "h/X"}, 20)

    def test_unannotated_data_and_partial_annotation(self):
        report = ("Found 1 unannotated drivers.\n clkload8/X\n"
                  "Found 0 partially unannotated drivers.\n")
        self.report.write_text(report)
        check_annotation(self.report)
        for bad in (report.replace("clkload8", "gate1"), report.replace("0 partially", "1 partially")):
            self.report.write_text(bad)
            with self.assertRaisesRegex(ValueError, "missing parasitics"):
                check_annotation(self.report)
