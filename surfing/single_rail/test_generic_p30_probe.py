"""Check the P30 comparison offline, including failures with correct sums."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.single_rail import p30_probe as probe, qualification


class P30ProbeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.baseline, cls.streams = probe._inputs()

    def test_streams_match_the_independent_dot_reference(self):
        from kernels import reference

        for role, expected in (("probe", [530, 108, 101, 313, 338, 372, 336, 388]),
                               ("independent", [172, 85, 401, 328, 278, 463, 162, 249])):
            sums = [reference.evaluate("dot4", dict(a=w & 0xffff, b=w >> 16))["sum"]
                    for w in self.streams[role]]
            self.assertEqual(sums, expected)

    def test_replay_runs_both_bursts_after_a_guard_miss(self):
        def measure(variant, schedule, folder, words, read_ps, *, measure_only, directed):
            self.assertEqual(schedule, self.baseline["schedule"])
            self.assertEqual(read_ps, 2925.799)
            self.assertTrue(directed)
            self.assertFalse(measure_only)
            self.assertEqual(words, self.streams[folder.name])
            self.assertEqual(probe.digest(variant / "route/design.spef"),
                             self.baseline["route"]["sha256"]["design.spef"])
            return dict(verdict="fail", errors={"d": 1}), []

        with TemporaryDirectory() as tmp, patch.object(qualification, "_measure", side_effect=measure) as mock, \
                patch.object(probe, "_record", return_value={"passed": False}):
            out = Path(tmp) / "run"
            self.assertFalse(probe.replay(out)["passed"])
            self.assertEqual([call.args[2].name for call in mock.call_args_list], list(probe.ROLES))
            with self.assertRaises(FileExistsError):
                probe.replay(out)

    def test_reject_changed_source_or_selection(self):
        with patch.object(probe, "P30_SHA256", "0" * 64):
            with self.assertRaisesRegex(ValueError, "P30 trial"):
                probe._inputs()
        with patch.object(probe, "SELECTION_SHA256", "0" * 64):
            with self.assertRaisesRegex(ValueError, "selection"):
                probe._inputs()

    def test_saved_report_and_tampering(self):
        saved = probe.check()
        self.assertEqual(saved["launches"], 16)
        for key, value in (("read_ps", 2926), ("fixed_read", False), ("step_ps", 10),
                           ("guard_ps", 29), ("route_sha256", {}), ("words", [])):
            with self.subTest(key=key), TemporaryDirectory() as tmp:
                changed = deepcopy(saved)
                changed["bursts"]["independent"][key] = value
                path = Path(tmp) / "changed.json"
                path.write_text(json.dumps(changed))
                with self.assertRaises(ValueError):
                    probe.check(path)


if __name__ == "__main__":
    unittest.main()
