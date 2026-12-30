"""Check pin-backed synchronous dot measurements without rerunning the routes."""

from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.readout import routed


def load(name):
    folder = routed.replay.HERE
    return (
        json.loads((folder / f"{name}.json").read_bytes()),
        (folder / f"{name}-pins.json").read_bytes(),
    )


class DotTest(unittest.TestCase):
    def test_all_words(self):
        for name in ("routed-initial", "routed-early", "routed", "tight"):
            with self.subTest(name=name):
                row, payload = load(name)
                out = routed.verify(row, payload)
                self.assertEqual(out["rail_pulses"], 90)
                self.assertEqual([r["launch"] for r in out["capture"]], [None] * 3 + list(range(6)))
                self.assertEqual(row["drivers"], 2754)
                self.assertEqual(row["tx"]["changes"], 78)
                self.assertEqual(row["quality"]["logic_inputs"]["observed_rises"], 4806)
                self.assertTrue(out["common_ps"][0] < 2640 < out["common_ps"][1])
                self.assertEqual(row["passed"], name != "routed-initial")

    def test_guard_failures_and_repair(self):
        initial, _ = load("routed-initial")
        early, _ = load("routed-early")
        final, _ = load("routed")
        self.assertEqual(initial["output"]["margin_ps"]["setup"], -12.834)
        self.assertEqual(len(initial["tx"]["failures"]), 6)
        self.assertLess(initial["launch"]["slack_ps"]["tx_post"], 0)
        self.assertEqual(early["boundary"], final["boundary"])
        self.assertEqual(early["launch"]["slack_ps"]["tx_post"], 0.47)
        self.assertGreater(min(final["launch"]["slack_ps"].values()), 20)

    def test_generated(self):
        row, _ = load("tight")
        self.assertEqual(row["annotation"]["generated_masters"], 387)
        self.assertEqual(row["annotation"]["coupling_caps"], 6936)
        self.assertEqual(row["boundary"]["total_um2"], 15217.0944)
        for margin in (row["output"]["margin_ps"], row["launch"]["slack_ps"]):
            self.assertGreater(min(margin.values()), 10)
        self.assertEqual(row["output"]["common_ps"], [2617.5, 2940.5])

    def test_wrong_coverage_or_clock(self):
        row, payload = load("tight")
        for section, key in (
            ("boundary", "total_um2"),
            ("annotation", "coupling_caps"),
            ("source", "period_ps"),
            ("output", "read_ps"),
        ):
            bad = deepcopy(row)
            bad[section][key] += 1
            with self.subTest(section=section), self.assertRaises(ValueError):
                routed.verify(bad, payload)

    def test_swapped_evidence(self):
        row, _ = load("routed")
        _, events = load("routed-early")
        with self.assertRaisesRegex(ValueError, "wrong routed"):
            routed.verify(row, events)

    def test_driver_fixture(self):
        from surfing.readout import drivers

        path = routed.replay.HERE / "drivers.json"
        row = json.loads(path.read_bytes())
        self.assertEqual(row["deck_sha256"], routed.replay.digest(drivers.deck().encode()))
        self.assertEqual(row["includes_sha256"], load("tight")[0]["includes_sha256"])
        self.assertEqual([x["checks"]["passed"] for x in row["arms"]], [False, True, False, False])
        for arm in row["arms"]:
            self.assertEqual([r["load_ff"] for r in arm["loads"]], drivers.LOADS)
            self.assertEqual(arm["checks"], routed.launch.qualify(arm["observed"]))
            for guard, field in [("tx_pre", "lead_ps"), ("tx_post", "trail_ps")]:
                self.assertEqual(arm["observed"][guard][0], min(pin[field] for pin in arm["loads"]))
