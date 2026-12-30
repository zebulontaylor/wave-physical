"""Replay the Hamming receiver budget against the calibrated clock table."""

from copy import deepcopy
import json
import unittest

from receive import HERE, TOP, margins, report

EXAMPLE = report.ROOT.parent / "wave-lab/reports/calibration/example/hd25cbm"
SAVED = json.loads((HERE / "results.json").read_text())


class FastBridgeTest(unittest.TestCase):
    def test_inputs(self):
        hashes = SAVED["sha256"]
        block = SAVED["bridge"]
        self.assertEqual(block["rtl_sha256"], report.digest(HERE / (TOP + ".sv")))
        self.assertEqual(block["sha256"]["measure.tcl"], report.digest(report.HERE / "measure.tcl"))
        summary = json.loads((EXAMPLE / "summary.json").read_text())
        for name in ("routed.v", "routed.spef"):
            self.assertEqual(hashes[name], summary["sha256"][name])
        for file in (HERE / "sink.v", HERE / "output.tcl", EXAMPLE / "table.json"):
            self.assertEqual(hashes[file.name], report.digest(file))

    def test_root_fails_but_local_leaf_passes(self):
        block = SAVED["bridge"]
        self.assertEqual((block["clock_sinks"], block["endpoints"], block["uncertainty_ps"]), (6, 5, 20))
        table = json.loads((EXAMPLE / "table.json").read_text())
        self.assertEqual(set(SAVED["corners"]), set(report.CORNERS))
        for c, point in SAVED["corners"].items():
            scenario = table["scenarios"][c[:2]]["point"]
            for key in ("period_ps", "short_ps", "short_half_ps"):
                self.assertEqual(point[key], scenario[key])
            self.assertEqual(set(point["output"]), {"0", "5"})
            for percent, output in point["output"].items():
                with self.subTest(corner=c, percent=percent):
                    self.assertEqual(block["corners"][c][percent]["pulse_checks"], 12)
                    self.assertTrue(0 < output["early_ps"] <= output["late_ps"])
                    slack = margins(block, c, point, percent)
                    self.assertGreaterEqual(min(slack.values()), 0)
        ff = "ff_n40C_1v95"
        root = deepcopy(SAVED["corners"][ff])
        root["output"]["5"].update(early_ps=0, late_ps=0)
        self.assertEqual(margins(block, ff, root, "5")["data_setup"], -109)

    def test_validity_hold_limits_late_clock(self):
        ff = "ff_n40C_1v95"
        point = deepcopy(SAVED["corners"][ff])
        point["output"]["5"]["late_ps"] += 97
        slack = margins(SAVED["bridge"], ff, point, "5")
        self.assertEqual(slack["flags_hold"], -1)
        self.assertGreater(slack["data_hold"], 0)
