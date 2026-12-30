"""Exercise the PVT checker with small deterministic edge logs."""

from collections import defaultdict
from copy import deepcopy
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from pvt.closedloop import build, check


def fixture(stopped=False):
    trace = defaultdict(list)
    trace["RESET"] = [(30_000_000,)]
    starts = [18, 31, 44, 57]
    if stopped:
        trace["FAULT"] = [(705_000_000,)]
        trace["PARKED"] = [(890_000_000,)]
    else:
        trace["REQUEST"] = [(715_000_000, "6", "6700"), (1_725_000_000, "6", "6700")]
        trace["UNLOCK"] = [(1_041_000_000,)]
        starts += [119, 132, 145, 158]
    clocks = dict(launch=50000, sample0=30000, sample1=31000, sample2=32000, sample3=33000)
    rows = {}
    def level(i):
        return str(sum(c <= i for c in starts) % 2)
    for i in range(89 if stopped else 178):
        time = (2*i + 1)*5_000_000
        trace["L"].append((time+clocks["launch"], level(i)))
        taps = ""
        for b, k in enumerate((2, 2, 3, 3)):
            inst = f"sample{b}"
            t = time + clocks[inst]
            taps = level(i-k-1) + taps
            trace["C"].append((t, str(b), level(i-k)))
            delay = 10000*k - 5000
            if i == 0 or i in starts:
                trace["D"].append((t + delay*1000, str(b), level(i)))
            for direction in ("rise", "fall"):
                rows[f"{inst}/D:{direction}"] = dict(early_ps=delay-1, late_ps=delay+1,
                                                      setup_ps=60, hold_ps=-10)
        trace["R"].append((time, level(i), taps))
    return trace, clocks, rows, stopped


def settings():
    return dict(reference_ps=10000, hold_cycles=13, entries=[
        dict(counts=[1, 1, 1, 1], clk_code=1, period_ps=2100, grid_ps=[2100], margin_fs=50,
             corners=["ff_n40C_1v95"]),
        dict(counts=[2, 2, 3, 3], clk_code=6, period_ps=6700, grid_ps=[6700], margin_fs=60,
             corners=["ss_n40C_1v60"])])


class FourTapTests(unittest.TestCase):
    def test_valid(self):
        for stopped in (False, True):
            samples, pins = check.sensor_trace(*fixture(stopped))
            self.assertEqual([row["counts"] for row in samples], [[2, 2, 3, 3]] * (4 if stopped else 8))
            self.assertEqual(len(pins), 4)
            self.assertEqual(samples[0]["taps"][:3], [0, 3, 15])
            self.assertEqual(samples[1]["taps"][:3], [15, 12, 0])

    def test_direct_connection_uses_the_control_sdf(self):
        info = build.read(build.ARCHIVES["tile_cm3100"] / "manifest.json")
        info["control"] = dict(samples=[f"_q{n}_" for n in range(4)])
        table = settings()
        source = build.bench("example", info, list(build.selections(table)), table)
        self.assertIn("pvt_control_wave control", source)
        self.assertIn("wire sensor_input = probe", source)
        self.assertNotIn("sensor_input <= probe", source)
        self.assertEqual(source.count("$sdf_annotate"), 6)
        self.assertEqual(source.count("always @(posedge control."), 4)

    def test_controller_insertion_at_the_request(self):
        trace, *rest = fixture()
        trace["REQUEST"] = [(t + 100_000, *args) for t, *args in trace["REQUEST"]]
        check.sensor_trace(trace, *rest, routed=True)
        with self.assertRaises(ValueError):
            check.sensor_trace(trace, *rest)
        trace["REQUEST"][1] = (1_735_000_000, "6", "6700")
        with self.assertRaises(ValueError):
            check.sensor_trace(trace, *rest, routed=True)

    def test_routed_taps_are_sampled_at_their_inserted_clock_edges(self):
        trace, *_ = fixture()
        cells = [f"input{bit}" for bit in range(4)]
        trace["S"] = [(t + 1000, str(b), taps[3-b])
                      for t, _, taps in trace["R"] for b in range(4)]
        with TemporaryDirectory() as temp:
            path = Path(temp) / "control_demo.sdf"
            path.write_text("(TIMESCALE 1ns)\n" + "".join(
                f"(INTERCONNECT ref_clk {name}/CLK (0:0:0.001000))\n" for name in cells))
            metadata = dict(samples=cells, annotation={"demo": {"sdf_sha256": check.digest(path)}})
            args = trace, path.parent, "demo", metadata
            self.assertEqual(check.control.check_samples(*args), dict.fromkeys(cells, 1000))
            t, b, sample = trace["S"][80]
            for changed in ((t + 1, b, sample), (t, b, "x")):
                trace["S"][80] = changed
                with self.assertRaisesRegex(ValueError, "sampled a different tap"):
                    check.control.check_samples(*args)

    def test_sensor_path_rounding_requires_exact_arc_sum(self):
        sdf = """(TIMESCALE 1ns)
        (INTERCONNECT clk launch/CLK (0:0:0.000010) (0:0:0.000002))
        (INTERCONNECT clk sample0/CLK (0:0:0.000004) (0:0:0.000002))
        (INSTANCE launch) (DELAY (ABSOLUTE
          (IOPATH (posedge CLK) Q (0:0:0.000100) (0:0:0.000200))))
        (INTERCONNECT launch/Q inv/A (0:0:0.000001) (0:0:0.000002))
        (INSTANCE inv) (DELAY (ABSOLUTE (IOPATH A Y (0:0:0.000030) (0:0:0.000040))))
        (INTERCONNECT inv/Y sample0/D (0:0:0.000003) (0:0:0.000005))"""
        paths = check.control.sensor_paths(sdf, ["sample0"])
        self.assertEqual(paths, {"sample0/D:rise": (241, 6), "sample0/D:fall": (152, 6)})
        trace, clocks, timing, stopped = fixture()
        paths = {key: ((row["late_ps"] - 1)*1000, 6) for key, row in timing.items()}
        check.sensor_trace(trace, clocks, timing, stopped, paths=paths)
        delay, arcs = paths["sample0/D:rise"]
        paths["sample0/D:rise"] = delay + 1, arcs
        with self.assertRaisesRegex(ValueError, "disagrees with its SDF path"):
            check.sensor_trace(trace, clocks, timing, stopped, paths=paths)

    def test_guarded_half_period(self):
        path = dict(launch_setup_fs=-634899, launch_hold_fs=745765)
        table = dict(jitter_ps=5, drift_ppm=1000)
        self.assertEqual(check.launch_budget(path, table, 2100),
                         dict(setup_fs=1669899, hold_fs=297235))
        with self.assertRaises(ValueError):
            check.launch_budget(path, table, 1500)

    def test_archived_wrong_index_and_wrong_setting(self):
        original = build.read(build.HERE / "results.json")
        for key, value in (("clk_code", 3), ("period_ps", 3000), ("other_epoch_mismatches", 0),
                           ("receiver_captures", 399999)):
            data = deepcopy(original)
            data["corners"]["ss_n40C_1v60"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                check.verify_saved(data)

    def test_routed_controller_preserves_the_result(self):
        original = build.read(build.HERE / "tile_r3.json")
        routed = deepcopy(original)
        case = routed["corners"]["ss_n40C_1v60"]
        case["calibration"]["request_fs"] += 100_000
        check.compare_controllers(original, routed)
        case["launch"]["max_skew_fs"] += 1
        with self.assertRaisesRegex(ValueError, "changed launch"):
            check.compare_controllers(original, routed)

    def test_wrong_archive_type(self):
        with self.assertRaisesRegex(ValueError, "wrong design, monitor or controller"):
            check.archive("results.json", "tile_cm3100", routed=True)
        with self.assertRaisesRegex(ValueError, "wrong design, monitor or controller"):
            check.archive("results.json", "tile_cm3100", monitor="mixed4r")

    def test_timeout_is_distinct_from_rejection(self):
        original = build.read(build.HERE / "routed_tile_cm3100.json")
        for key in ("regression_exit_code", "validation_exit_code"):
            altered = dict(original, **{key: 0})
            with self.assertRaisesRegex(ValueError, "failure record"):
                check.verify_saved(altered)
        original["excluded"][check.STALL]["outcome"] = "stopped"
        with self.assertRaisesRegex(ValueError, "timeout"):
            check.verify_saved(original)

    def test_corrupt_trace(self):
        for key, index in (("L", 44), ("C", 90), ("D", 7), ("R", 70), ("REQUEST", 1)):
            trace, *rest = fixture()
            t, *values = trace[key][index]
            trace[key][index] = (t + 2000, *values)
            with self.subTest(key=key), self.assertRaises(ValueError):
                check.sensor_trace(trace, *rest)

    def test_reject_a_tap_that_reverts_after_settling(self):
        trace, *_ = fixture()
        t, level, _ = trace["R"][28]
        trace["R"][28] = (t, level, "0111")
        with self.assertRaisesRegex(ValueError, "reverted"):
            check.observed(trace["R"], 18)

    def test_reject_malformed_map(self):
        table = settings()
        self.assertEqual(build.presets(table), {1: 2100, 6: 6700})
        for key, value in (("clk_code", 1), ("clk_code", 16), ("clk_code", True),
                           ("period_ps", 2100), ("counts", [1, 1, 1, 1]),
                           ("counts", [2, 1, 3, 4]), ("corners", ["ff_n40C_1v95"])):
            bad = deepcopy(table)
            bad["entries"][1][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                build.presets(bad)

    def test_corner_selects_only_the_two_annotations(self):
        table = settings()
        info = build.read(build.assemble.ARCHIVE / "manifest.json")
        tags = list(build.selections(table))
        source = build.bench("example", info, tags, table)
        self.assertEqual(source.count("$sdf_annotate"), 4)
        self.assertEqual(source.count("CORNER_"), 2)
        self.assertEqual(source.count("$value$plusargs"), 1)
        self.assertIn("4'd6: period_ps = 6700", source)
        for tag in tags:
            self.assertEqual(source.count(tag), 2)
        for row in table["entries"]:
            row["corners"] = [row["corners"][0] + "_renamed"]
        self.assertEqual(source, build.bench("example", info, tags, table))

    def test_stop_forbids_requests(self):
        trace, *_ = fixture(True)
        marker = "PASS gate_tb safe_stop=1 checked=0"
        check.stopped_case(trace, marker)
        for key in ("REQUEST", "RUN", "CLK", "LOCK"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                check.stopped_case({**trace, key: [(720_000_000,)]}, marker)

    def test_rejection_requires_a_passing_control(self):
        trace = dict(TEST=[(1, "0", "1", "0")] + [(1, str(i), "0", "1") for i in range(1, 6)])
        check.challenges(trace)
        trace["TEST"][0] = (1, "0", "0", "1")
        with self.assertRaises(ValueError):
            check.challenges(trace)


if __name__ == "__main__":
    unittest.main()
