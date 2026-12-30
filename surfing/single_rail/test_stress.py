"""Check the fixed-read stress stream and localize failed relay and output bits."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.compile_dot.fast_dot import stimuli
from surfing.single_rail import check, stress
from surfing.single_rail.route import write_json
from surfing.single_rail.test_pulse_check import fixture


class StressTest(unittest.TestCase):
    def test_carries_and_repeated_words(self):
        words = stress.DIRECTED
        self.assertEqual([check.dot4(w) for w in words],
                         [60, 631, 631, 646, 511, 512, 512, 511, 357, 840, 454, 840])
        self.assertEqual(words[1], words[2])
        self.assertEqual(words[5] >> 16, words[6] & 0xffff)
        self.assertEqual(words[5] & 0xffff, words[6] >> 16)
        used = {word for rows in stimuli().values() for word, _ in rows}
        self.assertTrue(used.isdisjoint(words))

    def test_random_words_are_reproducible_and_separate(self):
        words = stress.random_words(12, 0x5eed)
        self.assertEqual(words[:3], [0x244a330c, 0xdaeb8ebd, 0x9d0023db])
        self.assertEqual(words, stress.random_words(12, 0x5eed))
        self.assertNotEqual(words, stress.random_words(12, 0x5eee))
        self.assertTrue(set(words).isdisjoint(stress.DIRECTED))
        self.assertTrue(set(words).isdisjoint(word for rows in stimuli().values() for word, _ in rows))
        with self.assertRaises(ValueError):
            stress.random_words(0, 0x5eed)

    def test_guard_misses_with_correct_sums(self):
        meta, time, volts = fixture()
        # Disturb only the guard on each side of the third E pulse.
        volts["d0"][1920 // 5] = 0
        volts["d0"][2050 // 5] = 0
        report = stress.audit(meta, time, volts, 250)
        self.assertEqual(report["observed_words"], report["expected_words"])
        self.assertEqual(report["verdict"], "fail")
        failure, = report["d_failures"]
        self.assertEqual((failure["pin"], failure["launch"], failure["word"]), ("d0", 2, 0x10001))
        self.assertLess(failure["setup_ps"], meta["guard_ps"])
        self.assertLess(failure["hold_ps"], meta["guard_ps"])
        self.assertEqual(report["d_limits"][0]["setup"], failure)
        self.assertEqual(report["d_limits"][0]["hold"], failure)

    def test_missing_data_rail_is_a_failure(self):
        meta, time, volts = fixture()
        volts["d0"][1990 // 5] = .5
        report = stress.audit(meta, time, volts, 250)
        failure, = report["d_failures"]
        self.assertEqual(failure["launch"], 2)
        self.assertIsNone(failure["setup_ps"])
        self.assertIsNone(failure["hold_ps"])
        self.assertEqual(report["d_limits"][0]["measured"], 49)
        self.assertEqual(report["verdict"], "fail")

    def test_wrong_and_indeterminate_output_bits(self):
        meta, time, volts = fixture()
        volts["sum0"][2050 // 5] = 0
        volts["sum8"][2650 // 5] = .5
        report = stress.audit(meta, time, volts, 250)
        self.assertEqual(report["observed_words"], [0, 0, None, None, 0])
        self.assertEqual([(e["launch"], e["bit"], e["observed"]) for e in report["read_failures"]],
                         [(2, 0, None), (3, 8, None)])
        volts["sum0"][2045 // 5] = 0
        report = stress.audit(meta, time, volts, 250)
        self.assertEqual(report["read_failures"][0]["observed"], 0)

    def test_no_implicit_training(self):
        for read in (None, 0, float("nan")):
            with self.assertRaisesRegex(ValueError, "fixed read"):
                stress.audit(*fixture(), read)

    def test_reject_changed_read_or_schedule(self):
        timing = {"eval_ps": [100]}
        training = dict(verdict="pass", read_ps=250, step_ps=5, fixed_read=False)
        fresh = dict(training, fixed_read=True)
        report = dict(route={}, parts={}, verdict="pass", training=training, fresh=fresh, schedule=timing)
        with TemporaryDirectory() as folder, patch.object(stress, "inventory", return_value=({}, {})):
            trial = Path(folder)
            write_json(trial / "schedule.json", timing)
            write_json(trial / "results.json", report)
            self.assertEqual(stress.trained(trial, trial), (timing, 250, 5))
            write_json(trial / "schedule.json", {"eval_ps": [110]})
            with self.assertRaisesRegex(ValueError, "schedule changed"):
                stress.trained(trial, trial)
            fresh["read_ps"] = 251
            write_json(trial / "results.json", report)
            with self.assertRaisesRegex(ValueError, "fixed-read"):
                stress.trained(trial, trial)
