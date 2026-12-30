"""Check the depth and clock controls without invoking a simulator."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import archive
from check_depth import filled, intermediates, pins
from phase import aperture, shifted
from preflight import read
from prepare_depth import bench, stages


class DepthTest(unittest.TestCase):
    def test_two_waves_on_each_side_of_a_bank(self):
        depth = dict(stage_widths=[64, 0, 1, 0, 40], middle_stages=[2])
        info = dict(middles=["mid"], words=3, depth=depth)
        first = pins.FIRST_SOURCE_FS
        rows = {f"mid/D:{edge}": {"hold_ps": 0} for edge in ("rise", "fall")}
        lines = [f"MID 0 {first} {first + 6000000} 3 18000 29000"]
        args = lines, info, {"mid": 0}, rows, 20, 1500000
        bank, = intermediates(*args)
        self.assertEqual((bank["stage"], bank["captures"]), (2, 3))
        depth["stage_widths"] = [64, 1, 0, 0, 40]
        with self.assertRaisesRegex(ValueError, "width differs"):
            intermediates(*args)

    def test_stage_ids_are_physical_ages(self):
        design = dict(top="tiledcompact_pipe", middles=["m2_0", "m1_1", "m1_0"])
        plan = dict(pipeline_cycles=3, stage_widths=[64, 2, 1, 40])
        self.assertEqual(stages(design, plan, plan), (3, [64, 2, 1, 40], [2, 1, 1]))
        design["middles"][0] = "m1_2"
        with self.assertRaisesRegex(ValueError, "midpoint banks"):
            stages(design, plan, plan)

    def test_phase_only_delays_specified_bank(self):
        info = dict(top="tiledcompact_wave", captures=["dst"], launches=["src"])
        triplets = "(0.001000:0.001500:0.002000) (0.003000:0.003500:0.004000)"
        body = ["(TIMESCALE 1ns)"]
        for name in ("dst", "src"):
            body.append(f"(INTERCONNECT clk {name}/CLK {triplets})")
        body.append(f"(INTERCONNECT src/Q dst/D {triplets})")
        sdf = "\n".join(body)
        for phase, target in ((2, 1), (-2, 2)):
            result = shifted(sdf, info, phase).splitlines()
            for i, row in enumerate(body):
                if i == target:
                    self.assertTrue(result[i].endswith(
                        "(0.003000:0.003500:0.004000) (0.005000:0.005500:0.006000))"))
                else:
                    self.assertEqual(row, result[i])
        with self.assertRaisesRegex(ValueError, "missing clock"):
            shifted(sdf.replace("src/CLK", "other/CLK"), info, -2)

    def test_midpoint_phase_keeps_outer_clock_difference(self):
        names = ["src", "mid", "dst"]
        info = dict(top="tiledcompact_pipe", captures=["dst"], launches=["src"],
                    middles=["mid"], depth={"phase_bank": "middle"})
        delay = "(0.001000:0.001500:0.002000)"
        sdf = "(TIMESCALE 1ns)\n" + "\n".join(
            f"(INTERCONNECT clk {name}/CLK {delay} {delay})" for name in names)
        for phase in (17, -24):
            times = pins.clock_insertions(shifted(sdf, info, phase), names)
            self.assertEqual(times["mid"] - times["src"], phase * 1000)
            self.assertEqual(times["src"], times["dst"])

    def test_drive_anchor_preserves_capture_phase_check(self):
        first = pins.FIRST_SOURCE_FS
        clock = first + 3_000_000 + 700_000
        margins = {"0": [1000, 1000], "1": [1000, 1000]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "events.log"
            path.write_text(f"D 1000 0\nC {clock} 0 0\nC {clock+1000000} 1 0\nE {clock+1900000}\n")
            args = path, 0, [1000, first+600000], [0, 0], 1000, 3, margins
            pins.check_pin(*args, 700000, drive_clock_fs=100000)
            with self.assertRaisesRegex(ValueError, "misaligned"):
                pins.check_pin(*args, 700000)
            with self.assertRaisesRegex(ValueError, "insertion"):
                pins.check_pin(*args, 700001, drive_clock_fs=100000)

    def test_every_filling_input_must_switch_after_its_edge(self):
        names = [f"src{i}" for i in range(64)]
        info = dict(launches=names, captures=["dst"])
        clocks = dict.fromkeys(names + ["dst"], 10000)
        first = pins.FIRST_SOURCE_FS + 10000
        lines = [f"FILL {j} {i} {first + 1000000*i + 200000} {i%2}" for j in range(64) for i in range(4)]
        self.assertEqual(filled(lines, info, clocks, 1000000, 4)["overlap_fs"], 800000)
        with self.assertRaisesRegex(ValueError, "changes"):
            filled(lines[:-1], info, clocks, 1000000, 4)
        lines[0] = f"FILL 0 0 {first} 0"
        with self.assertRaisesRegex(ValueError, "time"):
            filled(lines, info, clocks, 1000000, 4)

    def test_source_clock_and_drive_are_independent(self):
        info = dict(top="tiledcompact_wave", launches=[f"src{i}" for i in range(64)],
                    captures=[f"dst{i}" for i in range(40)], middles=[], seed="0xd1b54a32d192ed03",
                    depth=dict(high_ps=742, drive_launch=True, directed=["aaaaaaaaaaaaaaaa"]))
        source = bench("clocktest", info, {})
        self.assertIn("if (clk) #742; else #(period_ps - 742);", source)
        self.assertIn("@(posedge launch_clk[0]);\n            #(period_ps / 2.0);", source)
        self.assertIn("stream[16] = 64'haaaaaaaaaaaaaaaa;", source)
        self.assertIn("answers[i-latency+1]", source)

    def test_odd_input_margin_with_same_extreme_for_both_sides(self):
        info = dict(launches=["src"], depth={"drive_launch": True},
                    annotation={"tt": {"sdf_sha256": "sdf"}})
        row = {(k, e): 0 for k in ("wire", "SETUP", "HOLD") for e in ("posedge", "negedge")}
        raw = ({"src": row}, None, "dst", 20, {"raw_sdf_sha256": "raw"})
        with patch("phase.launch.load", return_value=raw), \
                patch("phase.clock_insertions", return_value={"src": 0, "dst": 19000}):
            report = aperture(None, "tt", 1345, info, "")
        for side in ("setup", "hold"):
            self.assertEqual(report["worst"][side][side + "_slack_fs"], 652500)

    def test_reject_directed_input_substitution(self):
        record = read(archive.RESULTS / "pareto_directed1336.json")
        archive.verify(record)
        record["directed"][0] = "0000000000000001"
        with self.assertRaisesRegex(ValueError, "directed sequence"):
            archive.verify(record)

    def test_reject_altered_measurement(self):
        result = read(archive.RESULTS / "pareto_k3d.json")
        archive.verify(result)
        case = result["cases"]["tt_1591"]
        next(iter(case["pins"].values()))["first_capture_fs"] += 1591000
        with self.assertRaisesRegex(ValueError, "receiver timing"):
            archive.verify(result)
        fail = read(archive.RESULTS / "pareto_probe_2028.json")
        fail["cases"]["tt_2028"]["pulse"]["margin_fs"] = 999
        with self.assertRaisesRegex(ValueError, "pulse evidence"):
            archive.verify(fail)


if __name__ == "__main__":
    unittest.main()
