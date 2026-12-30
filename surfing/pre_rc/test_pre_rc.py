"""Check placement, global guides and prediction errors without a physical build."""

import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.pre_rc import estimate, guide, validate
from surfing.wires.report import digest


class Forecast(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.graph = dict(ports={}, cells={"a":["g"], "b":["g"]},
                          nets={"t1":{"a:p":"output", "b:p":"input"}})
        (self.path/"graph.json").write_text(json.dumps(self.graph))
        (self.path/"cells.lef").write_text("""MACRO g
  ORIGIN 0 0 ;
  SIZE 1.000 BY 1.000 ;
  PIN p
    PORT
      LAYER met2 ;
      RECT 0.100 0.100 0.300 0.300 ;
    END
  END p
END g
""")
        (self.path/"placed.def").write_text("""UNITS DISTANCE MICRONS 1000 ;
 - a g + FIXED ( 0 0 ) N ;
 - b g + PLACED ( 2000 2000 ) S ;
""")
        self.strips = """t1
(
0 0 1000 3000 met2
0 2000 3000 3000 met3
2000 2000 3000 3000 met2
)
"""

    def test_no_routing_or_spice_inputs(self):
        pred = estimate.predict(self.path, model=None)
        row = pred["rc"]["t1"]
        self.assertAlmostEqual(row["length_um"], 5.2)
        self.assertAlmostEqual(row["cap_ff"], 2.6*(.214962+.136233))
        self.assertAlmostEqual(pred["sink_r"]["b:p"], 2.6*(.1567+.8929)+2*3.368786)
        for name in ("route.guide", "routed.spef", "routed.def", "rc.json", "sink_r.json"):
            (self.path/name).write_text("unused")
        self.assertEqual(pred, estimate.predict(self.path, model=None))

    def test_shared_three_terminal_length(self):
        total, paths = estimate.geometry([(0, 0), (5000, 3000), (2000, 4000)])
        self.assertEqual(total, (5, 4))
        self.assertEqual(paths, [(5, 3), (2, 4)])

    def test_mst_paths_accumulate_and_ignore_sink_order(self):
        points = [(0, 0), (1000, 2000), (2000, 2000), (3000, 0)]
        total, paths = estimate.geometry(points)
        self.assertEqual(total, (5, 2))
        self.assertEqual(paths[1], (2, 2))
        self.assertEqual(estimate.geometry([points[0], *reversed(points[1:])]),
                         (total, list(reversed(paths))))

    def test_guide_layers_and_vias(self):
        (self.path/"route.guide").write_text(self.strips)
        pred = guide.predict(self.path, model=None)
        self.assertEqual(pred["rc"]["t1"]["guide_steps"], 4)
        self.assertAlmostEqual(pred["sink_r"]["b:p"], 2.6*(.1567+.8929)+2*3.368786)
        self.assertEqual(pred["rc"]["t1"]["sinks"], ["b:p"])
        self.assertGreater(guide.predict(self.path)["rc"]["t1"]["cap_ff"], 0)

    def test_guide_detour(self):
        counts = [3, 4, 1, 0, 2, 2, 0]
        spans = guide.lengths(counts, [(10, 10), (2100, 2300)], [(0, 0), (2, 2)], 1000)
        self.assertAlmostEqual(sum(spans[:4]), 2.09+2.29+4)
        self.assertAlmostEqual(spans[0]/spans[2], 3)

    def test_guide_rejects_unconnected_and_missing_nets(self):
        for text in (self.strips.replace("0 0 1000 3000", "0 0 1000 1000"),
                     self.strips.replace("t1", "t2")):
            (self.path/"route.guide").write_text(text)
            with self.assertRaises(ValueError):
                guide.predict(self.path)

    def test_duplicate_sinks_rejected(self):
        self.graph["nets"]["n1"] = self.graph["nets"]["t1"]
        (self.path/"graph.json").write_text(json.dumps(self.graph))
        with self.assertRaisesRegex(ValueError, "duplicate sink"):
            estimate.predict(self.path)

    def test_wrong_units_rejected(self):
        (self.path/"placed.def").write_text("UNITS DISTANCE MICRONS 2000 ;")
        with self.assertRaisesRegex(ValueError, "coordinates"):
            estimate.predict(self.path)

    def test_histogram_includes_boundaries_and_overflow(self):
        truth = {"a":1, "b":2, "c":7}
        pred = [{"a":2, "b":4, "c":1}]*5
        result = validate.metrics(truth, truth, pred, [1, 2, 5])
        self.assertEqual(result["absolute_error_histogram"][0], [1, 1, 0, 1])
        self.assertEqual(result["mae"][0], 3)
        self.assertEqual(result["worst"]["placed"], ["c", 1, 7])


class Evidence(unittest.TestCase):
    def test_coverage_and_holdout(self):
        report = json.loads((estimate.HERE/"results.json").read_text())
        self.assertNotIn(report["calibration"], report["holdout"])
        self.assertEqual(set(report["holdout"]), set(validate.TRIALS))
        for name, expected in report["coefficients_sha256"].items():
            self.assertEqual(digest(estimate.HERE/name), expected)
        for trial in report["holdout"].values():
            for metric, values in trial["all"].items():
                groups = [row[metric] for row in trial["classes"].values()]
                self.assertEqual(values["n"], sum(g["n"] for g in groups))
                for i, hist in enumerate(values["absolute_error_histogram"]):
                    self.assertEqual(sum(hist), values["n"])
                    weighted = sum(g["n"]*g["mae"][i] for g in groups)/values["n"]
                    self.assertAlmostEqual(values["mae"][i], weighted, delta=.000101)
                self.assertLess(values["mae"][2], values["mae"][0])
                self.assertLess(values["mae"][4], values["mae"][0])

    def test_mirrors(self):
        trials = json.loads((estimate.HERE/"results.json").read_text())["holdout"]
        base = trials["cut2_tx2"]["examples"]
        repair = trials["cut2_guide"]["examples"]
        self.assertEqual(base["n574"]["placed_ff"], base["n816"]["placed_ff"])
        self.assertGreater(base["n574"]["guided_ff"], 2*base["n816"]["guided_ff"])
        self.assertEqual(base["n574"]["placed_ff"], repair["n574"]["placed_ff"])
        self.assertLess(repair["n574"]["guided_ff"], base["n574"]["guided_ff"])
