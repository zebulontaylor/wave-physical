"""Check the transition from training to a fixed read and identical pulse schedule."""

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.single_rail import __main__ as experiment
from surfing.single_rail.route import write_json


class ExperimentTest(unittest.TestCase):
    def trial(self, root, verdicts, **options):
        write_json(root / "design.json", {"banks": [{"relays": 24}, {"relays": 10}]})
        timing = {"period_ps": 2500, "eval_ps": [2000, 4000]}
        with patch("surfing.single_rail.evidence.inventory", return_value=(
                {"core_area_um2": 6250}, {"pulse": {"cells": 34}})), \
                patch.object(experiment, "burst", side_effect=verdicts) as burst, \
                redirect_stdout(StringIO()):
            result = experiment.run(root, root / "test", timing, 5, **options)
        return result, burst.call_args_list

    def test_training_is_unranked(self):
        with TemporaryDirectory() as d:
            result, calls = self.trial(Path(d), [dict(verdict="pass", errors={}, read_ps=4800)],
                                       train_only=True)
            self.assertEqual(len(calls), 1)
            self.assertEqual(result["verdict"], "training")
            self.assertNotIn("gdots_s_mm2", result)

    def test_read_is_fixed_on_distinct_holdout(self):
        with TemporaryDirectory() as d:
            result, calls = self.trial(Path(d), [
                dict(verdict="pass", errors={}, read_ps=4800),
                dict(verdict="pass", errors={}, read_ps=4800, occupied_mw=1.2)])
            self.assertEqual(result["gdots_s_mm2"], 64)
            training, fresh = [call.args for call in calls]
            self.assertEqual(len(training[3]), 8)
            self.assertEqual(len(fresh[3]), 12)
            self.assertTrue(set(training[3]).isdisjoint(fresh[3]))
            self.assertIsNone(training[4])
            self.assertEqual(fresh[4], 4800)
            self.assertEqual(training[1], fresh[1])

    def test_rejected_bursts_have_no_throughput(self):
        fail = dict(verdict="fail", read_ps=4800, errors={"pulse": 1})
        for cases in ([fail], [dict(verdict="pass", read_ps=4800, errors={}), fail]):
            with TemporaryDirectory() as d:
                result, calls = self.trial(Path(d), cases)
                self.assertEqual(len(calls), len(cases))
                self.assertNotIn("gdots_s_mm2", result)
                self.assertEqual(result["verdict"], "fail")

    def test_cannot_change_reference(self):
        with patch.object(experiment.spice, "prepare", return_value={}), \
                patch.object(experiment.spice, "simulate"), \
                patch.object(experiment.pulse_check, "measure", return_value={
                    "expected_words": [1], "read_ps": 2500}):
            with self.assertRaisesRegex(ValueError, "incorrect dot product"):
                experiment.burst(None, {"eval_ps": [0]}, Path("."), [(0, 0)], None, 5, False)
