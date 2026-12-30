"""Exercise the annotation-independent clock and sensor checks on small traces."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from check_run import clock_trace, sensor_trace
from closedloop.three import check_restart
from prepare import bench, models, validate_table


def table():
    entries = [dict(clk_code=i, period_ps=period, lo=taps, hi=taps)
               for i, period, taps in ((1, 2000, 3), (2, 3000, 1), (3, 12000, 0))]
    return dict(feasible=True, reference_ps=10000, hold_cycles=8, sensor_bits=2,
                step_ps=100, entries=entries)


def bursts():
    # Raw edges start 1.5 ns after lock. Run then crosses two clock stages.
    run, restart = 85_000_000, 285_000_000
    edges = []
    for start, cycles, enabled in ((91_637_000, 9, 6), (291_637_000, 6, 6)):
        for i in range(cycles * 2):
            edges.append((start + 1_500_000*i, str(1 - i % 2), str(int(i < 2*enabled))))
    return dict(RESET=[(0,)], REQUEST=[(5_000_000, "2", "3000"), (205_000_000, "2", "3000")],
                LOCK=[(45_137_000,), (245_137_000,)], RUN=[(run,), (restart,)],
                RETUNE=[(103_000_000,)], DRAIN=[(115_637_000,)], STOP=[(120_000_000,)],
                UNLOCK=[(121_000_000,)], CLK=edges)


def sensor():
    """Two high pulses traverse a short path and a path longer than one reference cycle."""
    trace = dict(R=[], L=[], C=[], D=[])
    rows = {}
    clocks = dict(sample0=25000, sample1=35000, launch=45000)
    probe = ["0"]*4 + ["1"]*8 + ["0"]*18 + ["1"]*8 + ["0"]*10
    for i, level in enumerate(probe):
        t = (2*i + 1)*5_000_000
        trace["R"].append((t, level, probe[i-3] + probe[i-2]))
        trace["L"].append((t + clocks["launch"], level))
        for b, delay in enumerate((4000, 14000)):
            edge = t + clocks[f"sample{b}"]
            trace["C"].append((edge, str(b), probe[i-1-b]))
            if i == 0 or probe[i-1] != level:
                trace["D"].append((edge + 1000*delay, str(b), level))
            direction = "rise" if level == "1" else "fall"
            rows[f"sample{b}/D:{direction}"] = dict(early_ps=delay-1, late_ps=delay+1,
                                                  setup_ps=60, hold_ps=-10)
    cal = dict(clk_code=2, reset_release_fs=0, request_fs=200_000_000,
               unlock_fs=250_000_000, next_request_fs=450_000_000)
    return trace, clocks, rows, 20, cal, table()


class ThreeCycleTests(unittest.TestCase):
    def test_four_tail_edges(self):
        settings = dict(table(), capture_cycles=3)
        trace = bursts()
        with self.assertRaises(ValueError):
            clock_trace(trace, settings, 2)
        trace["CLK"][18:18] = [(118_637_000, "1", "0"), (120_137_000, "0", "0")]
        trace["CLK"].extend([(309_637_000, "1", "1"), (311_137_000, "0", "1")])
        trace.update(RETUNE=[(105_000_000,)], DRAIN=[(118_637_000,)], STOP=[(120_500_000,)])
        self.assertEqual(clock_trace(trace, settings, 2)["drain_cycles"], 4)
        with self.assertRaises(ValueError):
            clock_trace(trace, table(), 2)

    def test_restart_capture_index(self):
        cal, pins = dict(period_ps=1500, restart_fs=1000), dict(captures=["out"])
        clocks, answers = dict(out=12345), [0, 1, 1, 0]
        events = [(13345 + (3+i)*1_500_000, "0", str(i), str(v)) for i, v in enumerate(answers)]
        self.assertEqual(check_restart(events, cal, pins, clocks, answers), 4)
        for bad in (events[:-1], [(t-1_500_000, *rest) for t, *rest in events],
                    [(*row, "0") for *row, _ in events]):
            with self.assertRaises(ValueError):
                check_restart(bad, cal, pins, clocks, answers)


class ClosedLoopTests(unittest.TestCase):
    def test_table_uses_physical_decoder(self):
        settings = table()
        self.assertEqual(validate_table(settings), {1: 2000, 2: 3000, 3: 12000})
        for field, value in (("clk_code", 2), ("period_ps", 2050), ("lo", 2)):
            settings = table()
            settings["entries"][0][field] = value
            with self.assertRaises(ValueError):
                validate_table(settings)

    def test_no_period_argument(self):
        tile = dict(top="tiled_wave", seed="0x12345678",
                    launches=[f"in{i}" for i in range(64)], captures=[f"out{i}" for i in range(40)])
        source = bench("example", tile, table())
        self.assertEqual(source.count("$value$plusargs"), 1)
        self.assertEqual(source.count("$sdf_annotate"), 6)
        self.assertIn("case (code)", source)
        self.assertNotIn("period_ps=%d", source[source.index("$value$plusargs"):source.index("PASS ")])
        settings = table()
        settings["entries"].reverse()
        for entry in settings["entries"]:
            entry.update(tag="unknown", corner="unknown")
        self.assertEqual(source, bench("example", tile, settings))

    def test_shared_model(self):
        with TemporaryDirectory() as folder:
            paths = [Path(folder) / name for name in ("tile.v", "sensor.v")]
            text = "`timescale 1ps/1fs\n\nmodule inv(input A, output Y);\n    assign Y = !A;\nendmodule\n"
            for path in paths:
                path.write_text(text)
            self.assertEqual(models(paths), text)
            paths[0].write_text(text.replace("!A", "A"))
            with self.assertRaisesRegex(ValueError, "conflicting"):
                models(paths)

    def test_drain_and_restart(self):
        self.assertEqual(clock_trace(bursts(), table(), 2)["drain_cycles"], 3)
        for name, index, event in (("LOCK", 0, (46_000_000,)), ("CLK", 1, (93_000_000, "0", "1")),
                                   ("CLK", 12, (109_637_000, "1", "1")),
                                   ("REQUEST", 1, (205_000_000, "3", "12000"))):
            with self.subTest(name=name, index=index):
                bad = bursts()
                bad[name][index] = event
                with self.assertRaises(ValueError):
                    clock_trace(bad, table(), 2)

    def test_sensor_polarity(self):
        samples, _ = sensor_trace(*sensor())
        self.assertEqual([s["taps"] for s in samples], [1, 2, 1, 2])
        self.assertEqual([s["normalized"] for s in samples], [1]*4)

    def test_wrong_sensor_pins_or_source_code(self):
        for kind in ("D", "C", "L", "R", "code"):
            trace, clocks, rows, u, cal, settings = sensor()
            if kind == "code":
                cal["clk_code"] = 1
            else:
                i = 2 if kind == "D" else 15
                time, *rest = trace[kind][i]
                trace[kind][i] = (time + 2000, *rest)
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                sensor_trace(trace, clocks, rows, u, cal, settings)


if __name__ == "__main__":
    unittest.main()
