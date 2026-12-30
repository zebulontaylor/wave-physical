"""Recheck the capacitance updates, netlist and timing projections without ngspice."""

import json
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from unittest import TestCase

from surfing.burst_clock import bench, check, control, fit, generator, study

HERE = Path(__file__).resolve().parent


def load(name):
    return json.loads((HERE / name).read_bytes())


def unpack(trim):
    return generator.Trim(**dict(trim, taps=tuple(trim["taps"])))


class BurstTest(TestCase):
    def test_generated_cells(self):
        self.assertEqual(check.hardware(), load("results.json")["hardware"])
        self.assertEqual(sum(generator.cells().values()), 50)
        for n in range(1, 6):
            net = generator.burst(count=n)
            self.assertEqual(len({s.split()[0] for s in net}), len(net))
            self.assertFalse(any("pulse(" in s.lower() or "pwl(" in s.lower() for s in net))
            taps = [
                t for s in net if s.endswith("a22oi_1") for t in s.split() if t.startswith("burst_tap")
            ]
            self.assertEqual(taps, [f"burst_tap{i}" for i in range(2 * n)])
            self.assertIn(
                f"burst_tap{2 * n + 3}", next(s for s in net if s.startswith("Xburst_clr_n "))
            )
        for bad in (0, 6, True, 1.5):
            with self.assertRaises(ValueError):
                generator.burst(count=bad)
        with self.assertRaises(ValueError):
            generator.Trim(select=float("nan"))

    def test_fit_history(self):
        for file in ("fit.json", "pair.json", "loaded.json", "control_fit.json", "direct_fit.json"):
            data = load(file)
            target = fit.Target(count=data["count"], **data["target_ps"])
            steps = data["steps"]
            for i, row in enumerate(steps):
                trim = unpack(row["trim_ff"])
                rise, width = row["rise_ps"], row["high_ps"]
                error = max(abs(x - target.first - n * target.period) for n, x in enumerate(rise))
                error = max(
                    error,
                    max(abs(w - target.high) for w in width),
                    abs(row["select_ps"] - rise[0] - target.select),
                )
                self.assertEqual(round(error, 3), row["max_error_ps"])
                if i + 1 < len(steps):
                    predicted = fit.update(trim, rise, width, row["select_ps"], target, data["grid_ff"])
                    self.assertEqual(predicted, unpack(steps[i + 1]["trim_ff"]))
                if data["fixture"] == "dot4_reg" and not bench.ROOT.is_dir():
                    continue
                emit = {"inverters": fit.pilot, "dot4_reg": bench.deck, "ctrl_clk": control.fixture}[
                    data["fixture"]
                ]
                trial = bench.Trial(count=target.count, trim=trim, step=6 if emit is fit.pilot else 2)
                text = control.fixture(trial, direct=True) if file == "direct_fit.json" else emit(trial)
                self.assertEqual(sha256(text.encode()).hexdigest(), row["deck_sha256"])
            self.assertTrue(data["passed"])
            self.assertLessEqual(steps[-1]["max_error_ps"], 0.3)
        self.assertEqual(generator.Trim(), unpack(load("fit.json")["steps"][-1]["trim_ff"]))

    def test_lost_pulse(self):
        with self.assertRaises(ValueError):
            fit.update(generator.Trim(), [1200], [329], 1450, fit.Target(), 0.01)

    def test_idle_and_runt(self):
        t = [0, 900, 1100, 1200, 1900, 6900, 6950, 7100, 7900]
        v = [0, 0, 1.8, 0, 0, 0, 0, 0, 0]
        check.check_pin(t, v, bench.Trial("AI"), 1)
        for index, value in ((2, 1.55), (6, 0.25), (7, 1.8)):
            bad = v.copy()
            bad[index] = value
            with self.assertRaises(ValueError):
                check.check_pin(t, bad, bench.Trial("AI"), 1)

    def test_records(self):
        record = load("results.json")
        prior = load("../root_drive/dot.json")
        self.assertEqual(record["clock"], prior["annotation"]["clock"])
        self.assertEqual(set(record["cases"]), set(study.cases()))
        failures = set()
        for name, trial in study.cases().items():
            row = record["cases"][name]
            self.assertEqual(row["trial"], json.loads(json.dumps(asdict(trial))))
            self.assertEqual(row["checked_pins"], 20)
            self.assertEqual(
                [s["slot"] for s in row["active"]], [i for i, s in enumerate(trial.slots) if s == "A"]
            )
            self.assertEqual(len(row["generator_pj"]), len(trial.slots))
            for i, v in enumerate(row["generator_pj"]):
                self.assertEqual(v > 1, trial.slots[i] == "A")
            for peaks in row["inactive_peak_v"].values():
                self.assertLess(max(peaks.values()), 0.18)
            if bench.ROOT.is_dir():
                self.assertEqual(sha256(bench.deck(trial).encode()).hexdigest(), row["deck_sha256"])
            for k, v in check.evaluate(row, prior).items():
                self.assertEqual(row[k], v)
            if not row["passed"]:
                failures.add(name)
        self.assertEqual(failures, {"late_reset", "cap_minus_5", "cap_plus_5"})

    def test_clock_shift_breaks_hold(self):
        prior = load("../root_drive/dot.json")
        row = deepcopy(load("results.json")["cases"]["nom"])
        row["active"][0]["port_ps"][3] += 10
        self.assertLess(study.estimate(row, prior)["capture_hold"], 0)

    def test_direct_load(self):
        self.check_control("direct.json", True)

    def test_control_load(self):
        self.check_control("control.json", False)

    def check_control(self, file, direct):
        record = load(file)
        ref = load(
            "../../../wave-rv32/surfing/physical/measurements/estimated-tt-760-255-cpu/results.json"
        )
        self.assertEqual(
            ref["drivers"]["groups"]["root"]["known_load_ff"], [record["macro_load_ff"]] * 2
        )
        self.assertAlmostEqual(record["capture_load_ff"], 32 * (1.794 + 2))
        for name, row in record["cases"].items():
            trial = bench.Trial(**dict(row["inputs"], trim=unpack(row["inputs"]["trim"])))
            self.assertEqual(
                sha256(control.fixture(trial, direct).encode()).hexdigest(), row["deck_sha256"]
            )
            self.assertEqual(row["passed"], name not in ("cm5", "cp5"))
            self.assertAlmostEqual(
                sum(row["energy_pj"].values()) / trial.slots.count("A"), row["per_burst_pj"], places=5
            )
