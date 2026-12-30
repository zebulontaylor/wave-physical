"""Exercise the archived dot trials and their qualification boundaries offline."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.single_rail import qualification as q, stress


class QualificationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = q.read(q.FOLDER / "p1230e138.json")

    def test_all_archives(self):
        markers = set()
        for path in sorted(q.FOLDER.glob("*.json")):
            with self.subTest(path=path):
                record = q.read(path)
                if record["verdict"] == "pass":
                    self.assertNotIn(record["marker"], markers)
                    markers.add(record["marker"])
                    self.assertEqual([record[role]["launches"] for role in q.ROLES], [8, 12, 6, 6])
                else:
                    self.assertNotIn("gdots_s", record)
                    self.assertNotIn("marker", record)

    def test_nominal_pass_with_directed_hold_failure(self):
        record = self.record
        self.assertEqual((record["verdict"], record["stress_verdict"], record["overall_verdict"]),
                         ("pass", "fail", "fail"))
        directed = record["stress"]["directed"]
        self.assertEqual(directed["words"], list(stress.DIRECTED))
        self.assertEqual(directed["observed_words"], directed["expected_words"])
        self.assertEqual(directed["errors"], {"d": 1})
        failure, = directed["d_failures"]
        self.assertEqual((failure["pin"], failure["launch"], failure["hold_ps"]),
                         ("pin_l0_37_d", 5, 10.523))
        self.assertEqual(directed["d_limits"][0]["hold"], failure)
        self.assertEqual(record["fresh"]["occupied_start"], 3)
        self.assertEqual(record["fresh"]["occupied_pj"], 6.428307)

    def test_partial_trials_do_not_earn_rates(self):
        record = deepcopy(self.record)
        record["stress"] = {}
        self.assertEqual(q._summary(record)["overall_verdict"], "nominal_only")
        del record["holdout"]
        self.assertEqual(q._summary(record)["verdict"], "training")
        record["challenge"]["verdict"] = "fail"
        self.assertEqual(q._summary(record)["failed_role"], "challenge")
        record["holdout"] = self.record["holdout"]
        with self.assertRaisesRegex(ValueError, "continued"):
            q._summary(record)

    def test_signed_margins_include_failed_pins(self):
        record = q.read(q.FOLDER / "p1000e138.json")
        self.assertEqual((record["verdict"], record["failed_role"]), ("fail", "training"))
        training = record["training"]
        self.assertEqual(training["observed_words"], training["expected_words"])
        self.assertEqual(training["errors"], {"d": 30})
        self.assertEqual(training["d_limits"][0]["hold"]["hold_ps"], -19.905)
        self.assertEqual(training["d_limits"][1]["setup"]["setup_ps"], -13.665)

    def test_holdout_rejection_after_correct_sums(self):
        record = q.read(q.FOLDER / "look1180e114.json")
        self.assertEqual((record["verdict"], record["failed_role"]), ("fail", "holdout"))
        for role in q.ROLES:
            self.assertEqual(record[role]["expected_words"], record[role]["observed_words"])
        failure, = record["holdout"]["d_failures"]
        self.assertEqual((failure["pin"], failure["launch"], failure["hold_ps"]),
                         ("pin_l1_42_d", 1, 22.926))
        self.assertNotIn("gdots_s", record)

    def test_random_stress_rebuilds_its_words(self):
        record = q.read(q.FOLDER / "p1258e140.json")
        burst = record["stress"]["random"]
        self.assertEqual(burst["seed"], 46293)
        self.assertEqual(burst["words"], stress.random_words(12, 46293))
        self.assertEqual(burst["read_ps"], record["training"]["read_ps"])
        self.assertEqual([row["setup_ps"] for row in burst["d_failures"]], [-68.395, 24.533])
        self.assertEqual(record["stress"]["directed"]["verdict"], "pass")
        self.assertEqual(record["overall_verdict"], "fail")
        burst["seed"] += 1
        with self.assertRaisesRegex(ValueError, "seed"):
            q.validate(record)

    def test_calibration_replay_keeps_its_source(self):
        previous = q.read(q.FOLDER / "p1258e140.json")["stress"]["random"]
        record = q.read(q.FOLDER / "p1360e140.json")
        replay = record["stress"]["seed46293"]
        traces = record["schedule"]["calibration"]["traces"]
        self.assertEqual(traces["seed46293"], previous["samples_sha256"])
        self.assertEqual(replay["words"], previous["words"])
        self.assertEqual(replay["seed"], previous["seed"])
        self.assertEqual(replay["read_ps"], record["training"]["read_ps"])
        self.assertEqual(replay["verdict"], "pass")

    def test_independent_seed_on_short_route(self):
        record = q.read(q.FOLDER / "short1220e116.json")
        self.assertEqual(record["overall_verdict"], "pass")
        cases = [record[role] for role in q.ROLES] + list(record["stress"].values())
        self.assertEqual(sum(burst["launches"] for burst in cases), 68)
        self.assertEqual(record["stress"]["random"]["seed"], 46293)
        final = record["stress"]["seed57441"]
        self.assertEqual(final["seed"], 57441)
        self.assertEqual(final["words"], stress.random_words(12, 57441))
        self.assertEqual(final["read_ps"], record["training"]["read_ps"])
        self.assertEqual(final["d_limits"][0]["setup"]["setup_ps"], 32.582)

    def test_missing_read_and_short_pulses(self):
        for name, errors in (("short1000e104", {"e": 7, "d": 4, "read": 1}),
                             ("short1160", {"e": 2, "read": 1})):
            with self.subTest(name=name):
                record = q.read(q.FOLDER / (name + ".json"))
                burst = record["training"]
                self.assertEqual(burst["errors"], errors)
                self.assertIsNone(record["read_ps"])
                self.assertEqual(burst["observed_words"], [])
                self.assertIsNone(burst["occupied_pj"])
                self.assertIsNone(burst["occupied_mw"])
                self.assertNotIn("marker", record)
        control = q.read(q.FOLDER / "short1000e104.json")["leaf_measurements"]["training"]
        self.assertEqual(control[0]["min_e_leaf_ps"], 78.080)
        self.assertEqual(control[1]["min_e_peak_v"], 0.899873)

    def test_wrong_schedule_or_route(self):
        for key, value in (("guard_ps", 29), ("eval_width_ps", 139), ("period_ps", 950)):
            with self.subTest(key=key):
                record = deepcopy(self.record)
                record["schedule"][key] = value
                with self.assertRaises(ValueError):
                    q._schedule(record)
        for key in ("mapped.v", "design.spef"):
            with self.subTest(key=key):
                record = deepcopy(self.record)
                record["route"]["sha256"][key] = "0" * 64
                with self.assertRaisesRegex(ValueError, "archive"):
                    q.validate(record)

    def test_changed_burst(self):
        rows = q.stimuli()["holdout"]
        for key, value in (("read_ps", 2899.5), ("fixed_read", False), ("step_ps", 10),
                           ("observed_words", [0] * 6), ("guard_ps", 29), ("read_guard_ps", 19),
                           ("occupied_pj", 1), ("occupied_mw", 1), ("margin_ps", [19.999, 20])):
            with self.subTest(key=key):
                record = deepcopy(self.record)
                burst = record["holdout"]
                burst[key] = value
                with self.assertRaises(ValueError):
                    q._burst(record, "holdout", burst, record["leaf_measurements"]["holdout"], rows)

    def test_require_each_bank(self):
        rows = q.stimuli()["fresh"]
        for bank in range(len(self.record["banks"])):
            for key, value in (("min_fast_lead_ps", 19.999), ("min_fast_trail_ps", 19.999),
                               ("min_e_peak_v", 1.619), ("min_e_leaf_ps", 117.999),
                               ("min_reset_reserve_ps", -1)):
                with self.subTest(bank=bank, key=key):
                    leaves = deepcopy(self.record["leaf_measurements"]["fresh"])
                    leaves[bank][key] = value
                    with self.assertRaisesRegex(ValueError, "relay guard"):
                        q._burst(self.record, "fresh", self.record["fresh"], leaves, rows)
            burst = deepcopy(self.record["fresh"])
            burst["stages"][bank]["min_d_margin_ps"] = 29.999
            with self.assertRaisesRegex(ValueError, "relay guard"):
                q._burst(self.record, "fresh", burst, self.record["leaf_measurements"]["fresh"], rows)

    def test_replay_uses_one_read(self):
        calls = []

        def measure(variant, timing, folder, words, read_ps, **options):
            calls.append((folder.name, read_ps))
            self.assertEqual(timing, self.record["schedule"])
            if options.get("directed"):
                burst = self.record["stress"][folder.name]
                return burst, burst["leaf_measurements"]
            return self.record[folder.name], self.record["leaf_measurements"][folder.name]

        with TemporaryDirectory() as temp, patch.object(q, "_measure", measure):
            out = Path(temp) / "run"
            record = q.replay(q.FOLDER / "p1230e138.json", out)
            self.assertEqual(record["overall_verdict"], "fail")
            self.assertEqual(calls, [("training", None)] + [(role, self.record["read_ps"])
                                                          for role in ("fresh", "challenge", "holdout", "directed")])
            (out / "schedule.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "replay schedule"):
                q.replay(q.FOLDER / "p1230e138.json", out, measure_only=True)
