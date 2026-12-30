"""Check measured setup/hold intervals and the calibration-only trace reader."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.single_rail import generic_repair_windows as windows, generic_tune as tune
from surfing.single_rail.test_generic_transient import fixture


class IntervalTest(unittest.TestCase):
    def setUp(self):
        self.design = dict(cells=[
            dict(name=name, stage=index, type="pulse_relay", pins={"E": net})
            for index, name, net in ((0, "early", "a"), (0, "late", "a"),
                                     (0, "free", "b"), (1, "out", "c"))])
        self.fit = dict(eval_width_ps=120, guard_ps=30, stages=[
            dict(recovery_ps=210, relays=dict(early=[200, 460], late=[600, 80], free=[20, 300])),
            dict(recovery_ps=300, relays=dict(out=[150, -90]))])

    def test_guarded_intersection_and_direction(self):
        result = windows.intervals(self.design, self.fit, period_ps=1000)
        first, second = result["banks"]
        self.assertEqual(first["center_ps"], 570)
        self.assertEqual(first["deficit_ps"], 60)
        self.assertEqual(first["branches"]["a"]["relays"], ["early", "late"])
        self.assertGreater(first["branches"]["a"]["min_shift_ps"],
                           first["branches"]["a"]["max_shift_ps"])
        self.assertEqual(first["branches"]["b"]["shift_ps"], 0)
        relays = result["relays"]
        self.assertEqual(relays["early"]["shift_ps"], -40)
        self.assertEqual(relays["late"]["shift_ps"], 40)
        self.assertEqual(second["budget_ps"], 790)
        self.assertEqual(relays["out"]["upper_ps"], 880)
        self.assertEqual(relays["out"]["shift_ps"], 0)

    def test_reject_bad_inventory_and_period(self):
        for target in (1.5, 0, True):
            with self.assertRaisesRegex(ValueError, "period"):
                windows.intervals(self.design, self.fit, period_ps=target)
        self.design["cells"][0]["stage"] = 1
        with self.assertRaisesRegex(ValueError, "relay"):
            windows.intervals(self.design, self.fit, period_ps=900)


class CalibrationTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.fit = self.root / "fit2"
        self.fit.mkdir()
        meta, time, volts = fixture()
        cells = [dict(name=pulse["name"], type="pulse_relay", stage=i, pins={"E": pulse["e"]})
                 for i, stage in enumerate(meta["stages"]) for pulse in stage["pulses"]]
        self.design = dict(inputs=meta["input_ports"], outputs=meta["output_ports"], cells=cells)
        self.candidate = self.root / "candidate"
        self.candidate.mkdir()
        (self.candidate / "mapped.v").write_text("netlist")
        tune.write_json(self.candidate / "design.json", self.design)
        self.route = {key: tune.digest(self.candidate / key) for key in ("mapped.v", "design.json")}
        tune.write_json(self.candidate / "physical.json", dict(route_sha256=self.route))
        meta.update(corner="tt", supply_v=1.8, route_sha256=self.route)
        for key in volts:
            if key != "i(vdd)":
                volts[key] = [value * 1.8 for value in volts[key]]
        self.vectors = {role: list(zip(meta["words"], meta["expected_words"], strict=True))
                        for role in tune.CALIBRATION}
        meta["schedule"] = dict(meta["schedule"], calibration=dict(
            traces=dict(training={}), route_sha256=self.route, step_ps=5, corner="tt", supply_v=1.8))
        tune.write_json(self.fit / "schedule.json", meta["schedule"])
        read = None
        for role in tune.CALIBRATION:
            path = self.fit / role
            path.mkdir()
            (path / "run.sp").write_text("model")
            meta["sha256"] = {"run.sp": tune.digest(path / "run.sp")}
            tune.write_json(path / "meta.json", meta)
            raw = path / "trace.raw"
            raw.write_bytes(b"Variables:\n" + role.encode())
            report = windows.generic_transient.audit(meta, time, volts, read)
            read = report["read_ps"]
            report.update(route_sha256=self.route, input_words=meta["words"], sha256=meta["sha256"],
                          meta_sha256=tune.digest(path / "meta.json"), samples_sha256=tune.payload_sha256(raw))
            tune.write_json(path / "results.json", report)
        reader = patch.object(tune, "read_raw", return_value=(time, volts))
        reader.start()
        self.addCleanup(reader.stop)

    def collect(self):
        return windows._collect(self.fit, self.design, self.route, self.vectors)

    def test_replay_preserves_width_and_records_both_traces(self):
        fitted, traces, samples = self.collect()
        self.assertEqual(fitted["eval_width_ps"], 100)
        self.assertEqual(set(traces), {"training", "fresh"})
        self.assertEqual(len(samples), 13)
        self.assertEqual(samples["l0_10"]["min_eval_leaf_ps"], 100)
        self.assertEqual(fitted["calibration"]["source"], "fit2")

    def test_reject_changed_trace_or_deck(self):
        path = self.fit / "fresh"
        (path / "run.sp").write_text("changed")
        with self.assertRaisesRegex(RuntimeError, "deck"):
            self.collect()
        (path / "trace.raw").write_bytes(b"different")
        with self.assertRaisesRegex(RuntimeError, "trace"):
            self.collect()

    def test_reject_replaced_calibration_folder(self):
        path = self.fit / "fresh"
        path.rename(self.root / "other")
        path.symlink_to(self.root / "other")
        with self.assertRaisesRegex(ValueError, "local calibration"):
            self.collect()

    def measure(self):
        words = {role: [word for word, _ in rows] for role, rows in self.vectors.items()}
        with (patch.object(windows.generic_vectors, "word_bursts", return_value=words),
              patch.object(windows.generic_vectors, "results", side_effect=lambda d, words: words)):
            return windows.measure(self.candidate, self.root, period_ps=1000)

    def test_select_complete_pair_only(self):
        (self.root / "fit3/training").mkdir(parents=True)
        (self.root / "fit3/training/results.json").write_text("incomplete")
        for name in ("summary.json", "fit2/holdout", "fit3/holdout"):
            (self.root / name).write_text("reserved")
        result = self.measure()
        self.assertEqual(result["source"], "fit2")
        self.assertEqual(set(result["traces"]), {"training", "fresh"})

    def test_first_fit_replays_with_no_holdout_or_summary(self):
        first = self.fit.rename(self.root / "fit1")
        with patch.object(windows.generic_transient, "audit", wraps=windows.generic_transient.audit) as audit:
            result = self.measure()
        self.assertEqual(result["source"], "fit1")
        self.assertEqual(result["fitted"]["calibration"]["source"], "fit1")
        self.assertEqual(set(result["traces"]), {"training", "fresh"})
        self.assertEqual(audit.call_count, 2)
        self.assertIsNone(audit.call_args_list[0].args[-1])
        self.assertEqual(audit.call_args_list[1].args[-1],
                         tune._read(first / "training/results.json")["read_ps"])
        (first / "fresh/trace.raw").write_bytes(b"changed")
        with self.assertRaisesRegex(RuntimeError, "trace"):
            self.measure()

    def test_no_fresh_cannot_borrow_holdout(self):
        first = self.fit.rename(self.root / "fit1")
        (first / "fresh").rename(first / "holdout")
        with self.assertRaisesRegex(ValueError, "no usable"):
            self.measure()
