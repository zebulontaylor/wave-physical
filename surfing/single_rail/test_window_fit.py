"""Check guarded data windows and transfer of measured pulse timing."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.single_rail import pulse_check, stress, window_fit
from surfing.single_rail.test_pulse_check import fixture


def trace():
    meta, time, volts = fixture()
    stage = meta["stages"][0]
    for i, pulse in enumerate(stage["pulses"]):
        pulse["name"] = f"r{i}"
    # Widen E to 160 ps while retaining 25 ps of local FAST trail.
    for start in meta["launches_ps"]:
        for pin, fall in (("eval0", start + 260), ("e", start + 300)):
            volts[pin][(fall - 60) // 5:fall // 5] = [1] * 12
        volts["eval0"][(start + 260) // 5] = .5
    stage.update(eval_close_ps=260, min_eval_ps=140)
    meta.update(guard_ps=30, corner="tt", route_sha256={"mapped.v": "a"})
    meta["schedule"] = dict(period_ps=600, guard_ps=30, eval_width_ps=160,
                            phases_ps=[0], widths_ps=[300], eval_ps=[100],
                            stages=[dict(stage)])
    return meta, time, volts


def timing():
    fields = ("first_ps", "settled_ps", "reset_first_ps", "eval_opening_ps",
              "eval_closing_ps", "fast_opening_ps", "fast_closing_ps",
              "rise_late_ps", "fall_early_ps", "fall_late_ps", "eval_early_ps",
              "eval_late_ps", "eval_fall_early_ps", "eval_fall_late_ps",
              "x_late_ps", "reset_late_ps")
    return [dict(relays=[dict(name=f"r{i}", slack_ps={}, **dict.fromkeys(fields, 0))
                         for i in range(10)])]


class WindowFitTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.trial = Path(temp.name)
        self.meta, self.time, self.volts = trace()
        (self.trial / "schedule.json").write_text(json.dumps(self.meta["schedule"]))
        self.samples = {}
        for role in ("training", "fresh", "challenge"):
            path = self.trial / role
            path.mkdir()
            (path / "meta.json").write_text(json.dumps(self.meta))
            self.samples[path] = deepcopy((self.time, self.volts))
        for name, options in (
                ("vectors", dict(return_value=[(word, 0) for word in self.meta["words"]])),
                ("read_raw", dict(side_effect=lambda path, stop: self.samples[path.parent])),
                ("payload_sha256", dict(return_value="samples"))):
            mock = patch.object(window_fit, name, **options)
            mock.start()
            self.addCleanup(mock.stop)

    def test_data_bounds_and_repair(self):
        volts = self.samples[self.trial / "challenge"][1]
        volts["d0"][1920 // 5] = 0
        volts["d0"][2110 // 5] = 0
        plan = window_fit.fit(self.trial, 750)
        calibration = plan["calibration"]
        self.assertEqual(calibration["traces"]["challenge"]["errors"], {"d": 1})
        self.assertEqual(plan["stages"][0]["relays"]["r0"], [119.5, 524.5])
        self.assertGreater(calibration["projected_min_margin_ps"], 0)
        self.assertEqual(plan, json.loads(json.dumps(plan)))
        self.assertEqual(window_fit.inputs(self.trial)[0]["r0"], (119.5, 524.5))
        with self.assertRaisesRegex(ValueError, "below minimum"):
            window_fit.fit(self.trial, plan["min_period_ps"] - 1)
        volts["d0"][2020 // 5] = 0
        with self.assertRaisesRegex(ValueError, "no reliable D band"):
            window_fit.fit(self.trial)

    def test_bad_clock_voltage_and_output(self):
        for pin, start, end, value in (("e", 740, 900, .88), ("x0", 2060, 2065, .5),
                                       ("sum0", 2060, 2065, .5), ("fast", 650, 655, 0)):
            meta, time, volts = trace()
            volts[pin][start // 5:end // 5] = [value] * ((end - start) // 5)
            with self.assertRaisesRegex(ValueError, "unusable pulse trace"):
                window_fit.measure(meta, time, volts)
        self.meta["guard_ps"] = 20
        with self.assertRaisesRegex(ValueError, "30 ps"):
            window_fit.measure(self.meta, self.time, self.volts)

    def test_calibration_selection_and_hashes(self):
        holdout = self.trial / "holdout"
        holdout.mkdir()
        (holdout / "meta.json").write_text("unused")
        plan = window_fit.fit(self.trial, training_only=True, reserve_ps=12)
        self.assertEqual(set(plan["calibration"]["traces"]), {"training"})
        self.assertEqual(plan["period_ps"], plan["min_period_ps"] + 12)
        with self.assertRaisesRegex(ValueError, "holdout"):
            window_fit.fit(self.trial, stress=holdout)
        meta = self.trial / "challenge/meta.json"
        meta.write_text(json.dumps(dict(self.meta, route_sha256={"mapped.v": "other"})))
        with self.assertRaisesRegex(ValueError, "route or simulation mismatch"):
            window_fit.fit(self.trial)
        meta.unlink()
        meta.symlink_to(holdout / "meta.json")
        with self.assertRaisesRegex(ValueError, "holdout"):
            window_fit.fit(self.trial)

    def test_directed_requires_explicit_opt_in_and_fixed_read(self):
        path = self.trial / "diagnostic"
        path.mkdir()
        (path / "meta.json").write_text(json.dumps(self.meta))
        self.samples[path] = deepcopy((self.time, self.volts))
        self.samples[path][1]["d0"][2110 // 5] = 0
        read = pulse_check.audit(self.meta, self.time, self.volts)["read_ps"]
        report = pulse_check.audit(self.meta, *self.samples[path], read)
        report["samples_sha256"] = "samples"
        (path / "results.json").write_text(json.dumps(report))
        with patch.object(stress, "DIRECTED", self.meta["words"]):
            base = window_fit.fit(self.trial)
            fitted = window_fit.fit(self.trial, stress=path)
            self.assertNotIn("directed", base["calibration"]["traces"])
            self.assertIn("directed", fitted["calibration"]["traces"])
            self.assertGreater(fitted["min_period_ps"], base["min_period_ps"])
            report["seed"] = 123
            (path / "results.json").write_text(json.dumps(report))
            with self.assertRaisesRegex(ValueError, "measurement mismatch"):
                window_fit.fit(self.trial, stress=path)

    def test_shortening_and_transfer(self):
        base = window_fit.fit(self.trial, 600)
        short = window_fit.fit(self.trial, 600, eval_width_ps=140, lead_ps="auto")
        source, target = timing(), timing()
        row = target[0]["relays"][0]
        row.update(settled_ps=20, eval_opening_ps=5, first_ps=30, eval_closing_ps=8)
        projected = window_fit.project(short, target, reference=source, target_ps=600)
        self.assertEqual(projected["calibration"]["source_eval_width_ps"], 160)
        self.assertNotIn("route_sha256", projected["calibration"])
        self.assertEqual(projected["calibration"]["source_route_sha256"], {"mapped.v": "a"})
        setup, hold = short["stages"][0]["relays"]["r0"]
        self.assertEqual(projected["stages"][0]["relays"]["r0"], [setup + 15, hold - 22])
        self.assertEqual(projected["stages"][0]["x_late_ps"], short["stages"][0]["x_late_ps"])
        self.assertEqual(short["stages"][0]["relays"]["r0"][1],
                         base["stages"][0]["relays"]["r0"][1] - 20)
        self.assertGreater(short["stages"][0]["advance_ps"], short["stages"][0]["lead_floor_ps"])
        floor = base["calibration"]["min_eval_width_ps"]
        self.assertEqual(window_fit.fit(self.trial, eval_width_ps="auto")["eval_width_ps"], floor)
        with self.assertRaisesRegex(ValueError, "below projected floor"):
            window_fit.project(short, target, reference=source, eval_width_ps=floor - 1)
        with self.assertRaisesRegex(ValueError, "FAST lead"):
            window_fit.fit(self.trial, lead_ps=1)
        row["name"] = "changed"
        with self.assertRaisesRegex(ValueError, "relay inventory"):
            window_fit.project(short, target, reference=source)

    def test_later_bank_uses_previous_edges(self):
        first = deepcopy(self.meta["stages"][0])
        first["pulses"] = [dict(first["pulses"][0], name="first", x="early")]
        del first["pulses"][0]["output"]
        self.volts["early"] = self.volts["x0"].copy()
        second = self.meta["stages"][0]
        for key in ("open_ps", "close_ps", "eval_open_ps", "eval_close_ps"):
            second[key] += 200
        for pin in ("eval0", "phase0", "e", "fast", "x0", "sum0"):
            self.volts[pin + "_next"] = [0] * 40 + self.volts[pin][:-40]
        second.update(root="phase0_next", eval_root="eval0_next")
        for pulse in second["pulses"]:
            pulse.update(e="e_next", fast="fast_next")
        second["pulses"][0]["x"] = "x0_next"
        self.volts["sum0"] = self.volts["sum0_next"]
        self.meta["stages"] = [first, second]
        banks = window_fit.measure(self.meta, self.time, self.volts)
        # Relative to launch, the second E opens 200 ps later. Relative
        # to the previous E rise it moves back 100 ps. The hold reference
        # is the previous FAST fall, 300 ps before the next launch.
        setup, hold = banks[0]["first"]
        self.assertEqual(banks[1]["r0"], (setup - 100, hold - 300))


if __name__ == "__main__":
    unittest.main()
