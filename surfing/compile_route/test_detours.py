"""Verify that reported detours and placement feedback use the same wire set."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from surfing.compile_route import detours, partition
from surfing.compile_route.test_partition import fixture, snapshot


class Detours(unittest.TestCase):
    def test_class_peak_and_ratio_both_required(self):
        rows = [dict(net="short", estimated_ff=1, measured_ff=9),
                dict(net="long", estimated_ff=10, measured_ff=13.5),
                dict(net="heavy", estimated_ff=4, measured_ff=15),
                dict(net="light", estimated_ff=8, measured_ff=12)]
        result = detours.classify(rows, limit=1)
        self.assertEqual(result["eligible"], 2)
        self.assertEqual([r["net"] for r in result["targets"]], ["heavy"])
        self.assertEqual(result["targets"][0]["weight"], 8.4375)
        self.assertEqual(partition.detour_weight(4, 0, .2), 64)
        self.assertEqual(partition.detour_weight(400, 0, .2), 100)
        self.assertEqual(partition.detour_weight(10, .01, 10), 0)
        self.assertRaises(ValueError, detours.classify, rows, limit=0)

    def test_same_pose_with_different_terminals_is_rejected(self):
        with TemporaryDirectory() as work:
            path = Path(work)
            layout = fixture(path)
            data = snapshot(layout)
            data["pins_sha256"] = partition.pin_digest(layout.graph)
            control = path/"control.json"
            control.write_text(json.dumps(data))
            self.assertEqual(partition.control(layout, control), data)
            net = next(iter(data["measured"]))
            layout.graph["nets"][net]["new:pin"] = "input"
            self.assertRaisesRegex(ValueError, "terminals", partition.control, layout, control)

    def test_incomplete_route_cannot_supply_feedback(self):
        with TemporaryDirectory() as work:
            self.assertRaisesRegex(ValueError, "audited", detours.report, Path(work))


if __name__ == "__main__":
    unittest.main()
