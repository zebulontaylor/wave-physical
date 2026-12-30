import tempfile
import unittest
from pathlib import Path

from activity import pins
from estimate import check_receiver, read_activity, verify_toggles
from recount import recount


class SavedResultsTest(unittest.TestCase):
    def test_matched_results(self):
        root = Path(__file__).resolve().parent / "results"
        for name, period, delays in [("b1", 3700, 65), ("hd25cbm", 900, 12)]:
            with self.subTest(name=name):
                pair = recount(root / name)
                self.assertEqual(pair["traffic"]["period_ps"], period)
                self.assertEqual(pair["traffic"]["results"], 9996)
                self.assertEqual(pair["wave"]["delay_cells"], delays)
                self.assertEqual(pair["pipe"]["result_q_transitions"], pair["wave"]["result_q_transitions"])


class ActivityTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.log = Path(folder.name) / "power.log"

    def test_unconnected_clock_outputs(self):
        cells = {"clkload0": ("sky130_fd_sc_hd__clkinv_1", {"A": "clknet"}),
                 "clkload1": ("sky130_fd_sc_hd__clkbuf_4", {"A": "clknet"})}
        self.assertEqual(pins(cells, {"launches": []}),
                         ["clk", "clkload0/A", "clkload0/Y", "clkload1/A", "clkload1/X"])

    def test_activity(self):
        names = ["clk", "ff/CLK", "ff/D"]
        rows = "window_fs 95101 295101\nclk 4 100000\nff/CLK 4 101000\nff/D 3 50000\n"
        self.log.write_text(rows)
        data = read_activity(self.log, names, first_fs=100, period=100, cycles=2)
        self.assertEqual(data["ff/D"], (3, 0.25))
        for bad in (rows.replace("295101", "295100"), rows.replace("4 101000", "3 101000"),
                    rows.replace("ff/D", "ff/Q"), rows + "ff/D 3 50000\n",
                    rows.replace("3 50000", "3 200001")):
            self.log.write_text(bad)
            with self.assertRaises(ValueError):
                read_activity(self.log, names, first_fs=100, period=100, cycles=2)

    def test_receiver_glitch(self):
        self.log.write_text("D 5 1\nD 11 0\nD 12 1\nC 15 0 1\nD 20 0\n")
        check_receiver(self.log, (2, 0.9), 10, 20)
        for bad in ((0, 1), (2, 1)):
            with self.assertRaises(ValueError):
                check_receiver(self.log, bad, 10, 20)

    def test_activity_alignment(self):
        info = {"launches": ["launch"], "captures": ["capture"]}
        cells = {"launch": ("ff", {"D": "a"})}
        words = [(i, 0) for i in [0, 0, 0, 1, 0, 0]]
        data = {"a": (1, 0.5), "launch/Q": (2, 0.5), "capture/Q": (0, 0)}
        verify_toggles(data, words, info, cells)
        data["launch/Q"] = (1, 0.5)
        with self.assertRaises(ValueError):
            verify_toggles(data, words, info, cells)
