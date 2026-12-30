"""Cross-check the saved CAE runs against the characterized library and pin inventories."""

from collections import Counter
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from pvt.gate import assemble
from pvt.gate.assemble import ARCHIVE, HERE, digest, pins, read
from pvt.gate.check import sample, vcs, witness
from gate.test_launch import RAW


class TrialInputs(unittest.TestCase):
    def test_input_hold_includes_launch_clock_skew(self):
        sdf = """(TIMESCALE 1ns)
            (INTERCONNECT clk start/CLK (0.0:0.0:0.720000))
            (INTERCONNECT clk q/CLK (0.0:0.0:0.300000))"""
        args = (dict(launches=["start"], captures=["q"]), 1000,
                dict(grid_ps=[1000]), dict(jitter_ps=5, drift_ppm=1000))
        limits = assemble.check_launch("example", RAW, sdf, *args)
        self.assertEqual(limits["worst"]["hold"]["hold_slack_fs"], 51000)
        with self.assertRaisesRegex(ValueError, "unsafe launch"):
            assemble.check_launch("example", RAW, sdf.replace("0.720000", "0.772000"), *args)

    def test_four_tap_tables_use_matching_layout(self):
        for design, archive in assemble.ARCHIVES.items():
            info = read(archive / "manifest.json")
            report = HERE.parent / f"datapath/{design}.json"
            name = "table" if design == "tile_cm3100" else design
            table = read(assemble.ROOT.parent / f"wave-eda/calibration/pvt/{name}.json")
            self.assertEqual(table["design"], design)
            self.assertEqual(table["sha256"]["datapath"], digest(report))
            self.assertTrue(info["check_launch_clocks"])
            self.assertEqual(read(report)["sha256"]["routed.v"], info["sha256"]["routed.v"])

    def test_binary_vectors_and_partial_failure(self):
        info = read(assemble.ARCHIVES["binary_dot"] / "manifest.json")
        with TemporaryDirectory() as folder:
            logs = Path(folder)
            (logs / "vectors.hex").write_bytes(assemble.binary_vectors(info))
            self.assertEqual(digest(logs / "vectors.hex"), info["sha256"]["vectors.hex"])
            self.assertEqual(len(assemble.trial.custom.saved(logs, info)), 10000)
            (logs / "example_stimulus.log").write_text("W 1000 0 0ff00 0\n")
            (logs / "example_bit0_events.log").write_text("D 3000 1\nC 4000000 0 0\n")
            (logs / "example_q.log").write_text("Q 4100000 0 1\nQ 4100000 1 0\n"
                                              "Q 4100000 2 0\nQ 4100000 3 0\n")
            error = witness(logs, "example", info, ("0", "0", "1", "0", "2", "4000000"),
                            150000, {info["captures"][0]: 50000}, 1900)
            self.assertEqual((error["expected_word"], error["observed_word"]), ("0x0", "0x1"))
        info["custom"]["launch"].reverse()
        with self.assertRaisesRegex(ValueError, "port order"):
            assemble.binary_vectors(info)

    def test_two_voltage_points_do_not_share_annotation(self):
        cases = ["ss_n40C_1v44", "ss_n40C_1v60"]
        info = dict(read(ARCHIVE / "manifest.json"), retune=None)
        source = assemble.bench("trial", info, cases)
        self.assertNotIn("period_ps=%d", source)
        self.assertEqual(source.count("$sdf_annotate("), 4)
        for tag in cases:
            self.assertIn(f"CORNER_{tag.upper()}", source)
            self.assertIn(f'../gate/trial/{tag}.sdf", dut,', source)
            self.assertIn(f'../gate/trial/sensor_{tag}.sdf", sensor,', source)
        retuned = assemble.bench("trial", dict(info, retune=[2, 6800]), cases)
        self.assertEqual(retuned, source.replace("period_ps = 3200;", "period_ps = 6800;"))
        with self.assertRaises(ValueError):
            assemble.settings([2, 6810])

    def test_wrong_tap_edge_rejected_on_incomplete_run(self):
        clocks = {"launch": 8, "sample0": 4, "sample1": 6}
        trace = {"L": [(8, "0"), (18, "1")],
                 "R": [(0, "0", "00"), (10, "1", "00"), (20, "1", "00"), (30, "1", "01")],
                 "C": [(24, "0", "1"), (26, "1", "0")]}
        self.assertEqual(sample(trace, clocks), [1, None])
        trace["C"][1] = (25, "1", "0")
        with self.assertRaisesRegex(ValueError, "tap sample"):
            sample(trace, clocks)


class SavedRuns(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = read(HERE / "results.json")
        cls.tile = read(HERE.parent / "datapath/tile_cm3100.json")["corners"]
        cls.taps = read(HERE.parent / "taps/results.json")["corners"]
        cls.info = read(ARCHIVE / "manifest.json")
        cls.cases = cls.report["cases"]
        cls.nominal = {r["corner"]: r for r in cls.cases if r["preset"] == "nominal"}

    def test_staged_layout_and_coverage(self):
        self.assertEqual(self.report["layout"], "tile_cm3100")
        self.assertEqual(self.report["vcs"], vcs.BASELINE)
        self.assertEqual(self.report["seed"], self.info["seed"])
        self.assertEqual(self.report["table_sha256"], digest(ARCHIVE / "table.json"))
        self.assertEqual(self.report["controller_sha256"], digest(assemble.prepare.CONTROLLER))
        self.assertEqual(len({(r["corner"], r["preset"]) for r in self.cases}), len(self.cases))
        self.assertEqual(self.nominal.keys(), self.tile.keys())
        self.assertEqual(self.nominal.keys(), self.taps.keys())
        for row in self.cases:
            tile, tap = self.tile[row["corner"]], self.taps[row["corner"]]
            self.assertEqual(row["sdf_sha256"], tile["sdf_sha256"])
            self.assertEqual(row["sensor_sdf_sha256"], tap["sdf_sha256"])
            self.assertEqual(row["lib_sha256"], tile["lib_sha256"])
            self.assertEqual(row["lib_sha256"], tap["lib_sha256"])

    def test_code_selected_by_taps(self):
        codes = assemble.validate_table(assemble.settings(None))
        self.assertEqual(codes, {1: 2100, 2: 3200, 3: 12400})
        for tag, row in self.nominal.items():
            tap = self.taps[tag]
            self.assertEqual(row["rise"], tap["nominal_rise"])
            if tap["decision"] == "fault":
                self.assertEqual(row["outcome"], "fault")
                for k in ("fall", "period_ps", "clk_code", "first_bad_launch"):
                    self.assertIsNone(row[k])
                self.assertEqual((row["checked"], row["restart_words"]), (0, 0))
            else:
                self.assertEqual(row["fall"], tap["nominal_fall"])
                self.assertEqual(row["rise"] ^ row["fall"], 3)
                self.assertEqual(row["clk_code"], {3: 1, 1: 2, 0: 3}[row["rise"]])
                self.assertEqual(row["period_ps"], codes[row["clk_code"]])

    def test_wrong_receiver_bit(self):
        for row in self.nominal.values():
            if row["outcome"] != "wrong_q":
                continue
            first = row["first_bad_launch"]
            self.assertEqual(row["checked"], first["index"])
            self.assertEqual(row["restart_words"], 0)
            checks = [first]
            if first["observed"] == "x":
                later = row["post_startup_bad_launch"]
                self.assertEqual(later["index"], 8)
                self.assertNotEqual(later["observed"], "x")
                checks.append(later)
            for bad in checks:
                bit = bad["bit"]
                self.assertEqual(bad["pin"], self.info["captures"][bit] + "/Q")
                word = pins.reference(self.info["top"], int(bad["input"], 16))
                self.assertEqual(word, int(bad["expected_word"], 16))
                self.assertEqual(bad["expected"], (word >> bit) & 1)
                self.assertNotEqual(bad["observed"], bad["expected"])
                self.assertEqual(str(bad["observed"]), bad["d"])
                if bad["observed"] != "x":
                    self.assertLess(bad["previous_d_fs"], bad["capture_fs"])
                    self.assertEqual(int(bad["observed_word"], 16) >> bit & 1, bad["observed"])

    def test_complete_streams_and_controls(self):
        self.assertEqual(Counter(r["outcome"] for r in self.nominal.values()),
                         {"pass": 7, "wrong_q": 7, "fault": 2})
        controls = [r for r in self.cases if r["preset"] == "retuned"]
        self.assertEqual({r["corner"] for r in controls},
                         {"ff_100C_1v65", "ss_n40C_1v44", "ss_n40C_1v60"})
        for r in self.cases:
            if r["outcome"] == "pass":
                self.assertEqual((r["checked"], r["restart_words"], r["drain_cycles"]), (10000, 4, 3))
                self.assertIsNone(r["first_bad_launch"])
                self.assertGreater(r["restart_fs"] - r["first_source_fs"], r["period_ps"] * 10000000)
        for r in controls:
            nominal = self.nominal[r["corner"]]
            self.assertEqual((nominal["outcome"], r["outcome"]), ("wrong_q", "pass"))
            self.assertEqual(r["period_ps"], self.tile[r["corner"]]["period_ps"])
            for field in ("rise", "fall", "clk_code", "sdf_sha256", "sensor_sdf_sha256"):
                self.assertEqual(nominal[field], r[field])
            self.assertNotEqual(r["period_ps"], nominal["period_ps"])

    def test_failed_batches_retain_status(self):
        failed = {r["run"] for r in self.cases if r["outcome"] != "pass"}
        for row in self.cases:
            self.assertRegex(row["summary_sha256"], "^[0-9a-f]{64}$")
            self.assertEqual((row["regression_exit"], row["validation_exit"]),
                             (3, 1) if row["run"] in failed else (0, 0))
            if "diagnostic" in row:
                d = row["diagnostic"]
                self.assertEqual((d["regression_exit"], d["validation_exit"]), (3, 1))


if __name__ == "__main__":
    unittest.main()
