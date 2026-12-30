"""Check the extraction sensitivity fit and the route left out of it."""

import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.rc_crosscheck import screen


class Screening(unittest.TestCase):
    def test_wire_scale_excludes_cells(self):
        rows = [dict(family="logic", local=7., flat=10., placement=1.,
                     guide=2., openrcx=2.)]
        model = screen.fit(rows)["logic"]
        self.assertEqual(model["wire_factor"], 1.5)
        self.assertEqual(screen.projected_ff(1., model, "placement"), 1.5)
        self.assertEqual(screen.projected_ff(1., model, "placement", high=True), 3.)
        self.assertEqual(screen.projected_ff(2., model, "guide", high=True), 3.)

    def test_placement_needs_no_target_extraction(self):
        model = json.loads(screen.TABLE.read_text())["fit"]["logic"]
        base = dict(rc={"n1":{"class":"logic", "cap_ff":2.}}, sink_r={"xg1:bf":45.})
        with patch.object(screen.estimate, "predict", return_value=base) as place, \
                patch.object(screen, "load", side_effect=AssertionError("unexpected extraction")):
            result = screen.predict("placed")
        place.assert_called_once_with("placed")
        self.assertEqual(result["rc"]["n1"]["cap_ff"], 2.*model["wire_factor"])
        self.assertEqual(result["sink_r"], {"xg1:bf":45.})

    def test_folded_test_route(self):
        report = json.loads(screen.TABLE.read_text())
        self.assertEqual(report["training"], ["padfree", "pack134"])
        self.assertEqual(report["test"], "folded")
        self.assertEqual(sum(r["nets"] for r in report["fit"].values()), 2*754)
        for stage in screen.STAGES:
            total = report["test_error"]["all"][stage]
            self.assertEqual(total["nets"], 754)
            self.assertLess(total["scaled_mae_ff"], total["original_mae_ff"])
            self.assertGreater(total["above_high"], 0)
        for stage in ("placement", "guide"):
            self.assertEqual(report["test_error"]["logic"][stage]["worst_net"], "n92")
            self.assertEqual(report["test_error"]["leaf"][stage]["worst_net"], "p0_2_l1")
