"""Check clock partitioning, signed arrivals and the integrated period search."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from strobe.integrate import connect
from strobe.integrate.__main__ import evaluate, select
from strobe.integrate.measure import relative_endpoints
from strobe.integrate.drain import input_window, output_limits
from strobe.integrate.variation import data_requirements, pulse_path
from variation.bounds import constraint


def row(code, setup=1800, hold=-1100, lo=-20, hi=30):
    needs = dict(setup=setup, hold=hold, pulse=800, internal=700, directional=800,
                 launch_setup=100, launch_hold=50)
    return dict(code=code, needs_fs={k: v * 1000 for k, v in needs.items()},
                clock=dict(launch_minus_capture_max_ps=-lo, launch_minus_capture_min_ps=-hi))


class IntegratedTest(unittest.TestCase):
    clock = dict(capture_cycles=2, step_ps=100, margin_ps=0, jitter_ps=0, drift_ppm=0)

    def test_split_only_clock_connections(self):
        ports = dict(clk=dict(bits=[2]))
        cells = {"source": dict(connections=dict(D=[3], CLK=[2])),
                 "dest": dict(connections=dict(D=[4], CLK=[2]))}
        module = dict(cells=cells, ports=ports, netnames=dict(d=dict(bits=[3, 4])))
        nets = dict(clk=dict(bits=[2]), code=dict(bits=[3, 4, 5]),
                    launch_clk=dict(bits=[6]), capture_clk=dict(bits=[7]))
        clock = dict(type="buf", connections=dict(A=[2], X=[6]))
        design = dict(modules=dict(top=module, buf=dict(ports={})))
        strobe = dict(netnames=nets, ports=nets, cells=dict(launch=clock))
        connect(design, "top", strobe, {"dest/D"})
        launch = cells["wp_strobe_launch"]["connections"]
        self.assertEqual(launch["A"], [2])
        self.assertEqual(cells["source"]["connections"], dict(D=[3], CLK=launch["X"]))
        capture = module["netnames"]["wp_strobe_capture_clk"]["bits"]
        self.assertNotEqual(launch["X"], capture)
        self.assertEqual(cells["dest"]["connections"], dict(D=[4], CLK=capture))
        with self.assertRaisesRegex(ValueError, "reserved"):
            connect(design, "top", strobe, {"dest/D"})

    def test_late_code_can_move_early_arrival_before_zero(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "paths.tsv"
            with path.open("w") as f:
                f.write("pin\tsense\tedge\tarrival_ps\tcapture_latency_ps\tmargin_ps\tslack_ps\n")
                for edge in ("rise", "fall"):
                    f.write(f"reg/D\tmin\t{edge}\t20.5\t100\t-5\t-74.5\n")
                    f.write(f"reg/D\tmax\t{edge}\t1050\t100\t50\t9000\n")
            for pin in relative_endpoints(Path(tmp), {"reg/D"}):
                self.assertEqual(pin["early_ps"] - pin["hold_ps"], -75)
                self.assertEqual(pin["late_ps"] + pin["setup_ps"], 1000)

    def test_pin_bounds_include_signed_checks_and_single_wire_triplet(self):
        raw = """
    (INTERCONNECT result_flop/Q out[0] (0.001200:0.001200:0.001200))
 (CELL
  (INSTANCE result_flop)
    (IOPATH CLK Q (0.090100:0.090100:0.090100) (0.120200:0.120200:0.120200))
    (INTERCONNECT data input_flop/D (0.000500:0.000500:0.000500) (0.000600:0.000600:0.000600))
 (CELL
  (INSTANCE input_flop)
    (SETUP (posedge D) (posedge CLK) (0.030000:0.030000:0.030000))
    (SETUP (negedge D) (posedge CLK) (0.025000:0.025000:0.025000))
    (HOLD (posedge D) (posedge CLK) (-0.015000:-0.015000:-0.015000))
    (HOLD (negedge D) (posedge CLK) (-0.030000:-0.030000:-0.030000))
"""
        clock = dict(capture_min_ps=200, capture_max_ps=210)
        self.assertEqual(output_limits(raw, clock, 1), (291, 332))
        self.assertEqual(input_window(raw, {"input_flop": (300000, 320000)}, 1000, 20),
                         (-675, 249))
        self.assertEqual(output_limits(raw, clock, 1, 50000), (286, 338))
        latencies = {"input_flop": (300500, 320500)}
        self.assertEqual(input_window(raw, latencies, 1000, 20), (-675, 250))
        self.assertEqual(input_window(raw, latencies, 1000, 20, 50000), (-674, 249))
        with self.assertRaisesRegex(ValueError, "coverage"):
            output_limits(raw, clock, 2)

    def test_no_double_counting_and_jitter(self):
        case = row(1, lo=300, hi=320)
        result = evaluate(case, dict(self.clock, jitter_ps=10), 1000)
        self.assertEqual(result["margins_fs"]["setup"], 180000)
        self.assertEqual(result["margins_fs"]["hold"], 90000)
        self.assertEqual(result["margins_fs"]["clock"], 180000)
        self.assertEqual(result["margins_fs"]["phase"], 174999)
        self.assertFalse(evaluate(row(1, hi=500), self.clock, 1000)["passed"])

    def test_clock_stages_preserve_polarity_and_strict_pulse_floor(self):
        steps = [((10, 20), True), ((40, 10), True)]
        self.assertEqual(pulse_path(steps, 0), (60, 20, 51))
        self.assertEqual(pulse_path(steps, 100000), (60, 20, 58))
        with self.assertRaisesRegex(ValueError, "inverted"):
            pulse_path(steps[:1], 50000)

    def test_strobe_mismatch_cancels_between_launch_waves(self):
        groups = dict(setup=[constraint("a", -1000, late=300), constraint("b", -990, late=600)],
                      hold=[constraint("c", 900, early=400)],
                      internal=[constraint("d", -200, early=400, late=600)],
                      directional=[constraint("e", -250, early=401, late=600)])
        needs, nodes = data_requirements(groups, 50000, skew=20, mismatch=100)
        self.assertEqual(nodes["setup"], "b")
        self.assertEqual(needs, dict(setup=1140, hold=-760, internal=270, directional=322))

    def test_reserve_applies_to_each_half_cycle_and_both_phase_extremes(self):
        case = row(1, lo=380, hi=400)
        case["phase_error_ps"] = 70
        case["needs_fs"].update(strobe=475000, pulse=950000)
        table = dict(self.clock, margin_ps=25)
        point = evaluate(case, table, 1000)
        self.assertEqual((point["phase_ps"], point["phase_min_ps"], point["phase_max_ps"]),
                         (390, 310, 470))
        self.assertEqual(point["margins_fs"]["phase"], 29999)
        self.assertEqual(point["margins_fs"]["clock"], 25000)
        self.assertTrue(point["passed"])
        for check in ("strobe", "pulse"):
            case["needs_fs"][check] += 1
            self.assertFalse(evaluate(case, table, 1000)["passed"])
            case["needs_fs"][check] -= 1

    def test_reselect_and_keep_failed_original(self):
        rows = [row(i, hold=-700) for i in range(8)]
        rows[2] = row(2)
        rows[4] = row(4, setup=1700)
        table = dict(self.clock, scenarios=dict(tt=dict(point=dict(code=0, period_ps=1000))))
        result = select("tt", rows, table)
        self.assertEqual(result["point"]["period_ps"], 900)
        self.assertEqual(result["point"]["code"], 4)
        self.assertFalse(result["original_check"]["passed"])
        self.assertEqual(result["original_check"]["margin_fs"], -300000)
        self.assertIsNone(select("tt", rows, dict(table, margin_ps=151))["point"])
        with self.assertRaisesRegex(ValueError, "missing"):
            select("tt", rows[:-1], table)


if __name__ == "__main__":
    unittest.main()
