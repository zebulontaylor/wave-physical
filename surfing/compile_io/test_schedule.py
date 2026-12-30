"""Check bounded scheduling and holdout isolation without invoking ngspice."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.compile_io import schedule as s


class Projection(unittest.TestCase):
    def test_wrong_capture_on_identical_samples(self):
        folder = Path(__file__).resolve().parent / "evidence/estimated-add8-balanced"
        plan = json.loads((folder / "schedule.json").read_bytes())
        chosen = folder / plan["trials"][-1]["path"]
        measured = json.loads((chosen / "results.json").read_bytes())
        negative = json.loads((folder / "wrong-cycle.json").read_bytes())
        for key in ("samples_sha256", "events_sha256", "deck_sha256", "source", "expected"):
            self.assertEqual(measured[key], negative[key])
        self.assertEqual(measured["cycles"], 2)
        self.assertEqual(negative["cycles"], 1)
        self.assertEqual(negative["read_ps"] + plan["selected"]["period_ps"], measured["read_ps"])
        self.assertFalse(negative["passed"])
        self.assertEqual(sum(row["bad_bits"] for row in negative["port_samples"][1]), 66)
        count = measured["coverage"]["receivers"]
        d = s.check.receiver(
            dict(
                negative,
                graph=dict(outputs=list(range(count))),
                pins={},
                capture_clocks=[f"pin_xout{i}_clk" for i in range(count)],
                capture_q=[f"out{i}" for i in range(count)],
            )
        )
        events = json.loads((chosen / "pins.json").read_bytes())
        with self.assertRaises(ValueError) as caught:
            s.check.capture(d, events)
        self.assertEqual(str(caught.exception), negative["errors"]["capture"])
        self.assertEqual(s.check.capture(dict(d, cycles=2), events), measured["output"])

    def test_balance_only_uses_training(self):
        for case in ("estimated-add8", "routed-small_hd"):
            folder = Path(__file__).resolve().parent / "evidence" / case
            first = json.loads((folder / "schedule.json").read_bytes())["trials"][0]
            report = json.loads((folder / first["path"] / "results.json").read_bytes())
            settings = s.proposals(report, report, first["period_ranges"], balance=True)
            self.assertTrue(settings)
            for item in settings:
                period = item["period_ps"]
                first_ps = period // 2 - period + 40
                phase = item["phase_ps"]
                self.assertLessEqual(first_ps, phase)
                self.assertLessEqual(phase, -40)
                self.assertEqual(phase % 5, 0)
                # Check the analytic solution against every admissible grid point.
                lead, trail = s.launch_slack(report, period)

                def slack(candidate):
                    delta = candidate - report["data_offset_ps"]
                    return min(lead - delta, trail + delta)

                maximum = max(slack(q) for q in range(first_ps, -39) if q % 5 == 0)
                self.assertAlmostEqual(slack(phase), maximum)
                self.assertGreaterEqual(slack(phase), 2 * report["step_ps"])

    def test_balanced_reserve_does_not_change_electrical_verdict(self):
        row = dict(
            source={"period_ps": 720},
            data_offset_ps=-144,
            step_ps=5,
            launch={"slack_ps": dict(tx_pre=9.99, tx_post=40, ext_pre=50, ext_post=100)},
        )
        record = dict(passed=True, period_ps=720)
        self.assertTrue(s.qualify(record, row, False))
        self.assertFalse(s.qualify(record, row, True))
        self.assertTrue(record["passed"])
        self.assertFalse(record["qualified"])
        row["launch"]["slack_ps"]["tx_pre"] = 10
        self.assertTrue(s.qualify(record, row, True))

    def test_measured_proposal(self):
        folder = Path(__file__).resolve().parent / "evidence/estimated-add8"
        plan = json.loads((folder / "schedule.json").read_bytes())
        first, second = plan["trials"]
        report = json.loads((folder / first["path"] / "results.json").read_bytes())
        bounds = s.windows(report, first["transition_bounds"])
        proposed = s.proposals(report, report, bounds)[0]
        self.assertEqual(proposed, plan["selected"])
        self.assertEqual(proposed, {name: second[name] for name in proposed})
        train = set(report["source"]["words"])
        path = folder / plan["holdout"]["path"] / "results.json"
        self.assertTrue(train.isdisjoint(json.loads(path.read_bytes())["source"]["words"]))

    def test_solver(self):
        d = dict(source=dict(period_ps=720, words=[0] * 9), corner="tt", useful=6, cycles=2, step_ps=5)
        observations = dict(
            start=(1098.194, 1, 2),
            end=(1288.226, 7, 3),
            data_slew=[33.405, 33.883],
            clock_slew=[19.585, 29.781],
        )
        choices = s.windows(d, observations)
        self.assertEqual(
            choices,
            [
                dict(cycles=1, min_ps=1436, max_ps=None),
                dict(cycles=2, min_ps=721, max_ps=1066),
                dict(cycles=3, min_ps=483, max_ps=530),
            ],
        )
        candidates = s.proposals(d, dict(errors={"capture": "negative capture margin"}), choices)
        self.assertEqual(candidates[0], s.setting(730, 2))
        self.assertEqual(len(candidates), 3)
        # The nearest setting can have a different latency at unchanged period.
        choices[2].update(min_ps=680, max_ps=790)
        candidates = s.proposals(d, dict(errors={"read": "bad"}, read_candidates_ps=[2910]), choices)
        self.assertEqual(candidates[0], s.setting(720, 3, 750))

    def test_reject_empty_interval(self):
        d = dict(source=dict(period_ps=500), cycles=1, step_ps=3)
        bounds = [dict(cycles=1, min_ps=800, max_ps=-1), dict(cycles=2, min_ps=520, max_ps=518)]
        self.assertEqual(s.proposals(d, dict(errors={"input": "fail"}), bounds), [])

    def test_observed_transitions(self):
        d = dict(
            source=dict(rise_ps=200, period_ps=700, words=[1, 0, 0]),
            supply_v=1.8,
            pins={},
            annotation={"ideal": False},
            graph={"outputs": [2]},
            expected=[1, 0, 0],
            capture_q=["out0"],
            capture_clocks=["clock"],
        )
        t = list(range(0, 2501, 5))

        def pulse(start, width):
            return [
                1.8 * max(0, min(1, (x - start + 20) / 40, (start + width + 20 - x) / 40)) for x in t
            ]

        clock = [sum(samples) for samples in zip(*(pulse(300 + 700 * i, 350) for i in range(3)))]
        volts = dict(clock=clock, pin_xout0_d=pulse(1080, 700))
        edges = s.samples(d, t, volts)
        self.assertEqual(edges["start"][0], 760)
        self.assertEqual(edges["end"][0], 800)
        self.assertEqual(edges["data_slew"], [24, 24])
        with self.assertRaises(ValueError):
            s.samples(dict(d, expected=[0, 0, 0]), t, volts)


class Freeze(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.work = self.root / "auto"
        self.train = [(1, 0), (2, 1)]
        self.other = [(3, 0), (4, 1)]
        self.passed = [True, True]

        def design(g, rows, corner, *, period, capture, read_ps, **kw):
            return dict(
                annotation={"mode": "estimated"},
                physical_kinds={"x": "unit"},
                source=dict(period_ps=period, words=rows),
                cycles=capture,
                read_delay_ps=read_ps,
            )

        def trial(d, work, lock):
            success = self.passed.pop(0)
            result = dict(
                read_ps=1000,
                passed=success,
                errors={} if success else {"read": "fault"},
                samples_sha256="aa",
                deck_sha256="bb",
                graph_sha256="cc",
            )
            work.mkdir()
            s.save(work / "results.json", result)
            return result

        for fn in (patch.object(s.bench, "design", design), patch.object(s, "trial", trial)):
            fn.start()
            self.addCleanup(fn.stop)

    def test_no_peek_or_retune(self):
        self.passed = [True, False]

        def holdout():
            self.assertTrue((self.work / "frozen.json").exists())
            self.assertFalse((self.work / "holdout").exists())
            return self.other

        result = s.select({}, self.train, self.work, period=860, holdout=holdout, require_disjoint=True)
        self.assertFalse(result["passed"])
        self.assertEqual(result["errors"], {"holdout": {"read": "fault"}})
        body = (self.work / "frozen.json").read_bytes()
        self.assertEqual(sha256(body).hexdigest(), result["frozen_sha256"])
        frozen = json.loads(body)
        self.assertEqual(frozen["schedule"], s.setting(860, 2))
        for key, x in frozen["schedule"].items():
            self.assertEqual(result["holdout"][key], x)
        self.assertEqual(len(result["trials"]), 1)

    def test_no_holdout_if_training_fails(self):
        self.passed = [False]
        result = s.select(
            {}, self.train, self.work, max_trials=1, holdout=lambda: self.fail("read holdout")
        )
        self.assertEqual(result["errors"], {"training": "trial limit"})
        self.assertFalse((self.work / "frozen.json").exists())
        self.assertIsNone(result["selected"])

    def test_reject_repeating_word(self):
        with self.assertRaisesRegex(ValueError, "repeats an input word"):
            s.select(
                {}, self.train, self.work, holdout=lambda: self.other + self.train, require_disjoint=True
            )

    def test_changed_freeze(self):
        def holdout():
            (self.work / "frozen.json").write_text("{}")
            return self.other

        with self.assertRaisesRegex(ValueError, "frozen schedule"):
            s.select({}, self.train, self.work, holdout=holdout)
