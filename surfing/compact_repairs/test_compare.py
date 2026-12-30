"""Check routing diagnostics and the connection from DEF to replay evidence."""

import json
from pathlib import Path
import tempfile
import unittest
from xml.etree import ElementTree

from surfing.compact_repairs.compare import GATE_140, centerlines, collateral, demand, markers


class RouteEvidence(unittest.TestCase):
    def test_figure_and_replay_use_the_audited_routes(self):
        root = Path(__file__).resolve().parent
        report = json.loads((root/"comparison.json").read_text())
        audit = json.loads((root/"cut2_guide.json").read_text())
        replay = json.loads((root.parent/"compact_rc/evidence/guide640_coupled.json").read_text())
        for trial in ("guides", "revised"):
            for name, value in report[trial]["sha256"].items():
                self.assertEqual(value, audit["sha256"][name], name)
        self.assertEqual(report["guides"]["changed"], audit["repaired_guides"])
        self.assertEqual(audit["sha256"]["routed.spef"], replay["annotation"]["spef_sha256"])
        self.assertEqual(audit["sha256"]["graph.json"], replay["annotation"]["graph_sha256"])
        figure = ElementTree.parse(root/"rails.svg")
        labels = [text.text for text in figure.iter("{http://www.w3.org/2000/svg}text")
                  if text.text.endswith(" µm") and " Ω " in text.text]
        expected = []
        for trial in ("original", "revised"):
            for key in GATE_140:
                wire = report[trial]["wires"][key]
                expected.append(f'{wire["cap_ff"]:.2f} fF · {wire["max_res_ohm"]:.2f} Ω'
                                f' · {wire["length_um"]:.2f} µm')
        self.assertEqual(labels, expected)

    def test_keep_load_regressions_on_untouched_guides(self):
        before = {key: dict(cap_ff=5) for key in ("t2", "n2", "t3", "n3")}
        after = {**before, "t2": dict(cap_ff=2), "n3": dict(cap_ff=7)}
        report = collateral(before, after, ["t2"])["data"]
        self.assertEqual(report["max_delta_net"], "n3")
        self.assertEqual(report["delta_ff"]["n"], 3)
        self.assertEqual(report["delta_ff"]["maximum"], 2)

    def test_guides_must_fit_together(self):
        original = {net: [(0, 0, 100, 100, 2)] for net in ("n1", "t2")}
        imported = {net: [(0, 0, 100, 200, 2)] for net in original}
        with self.assertRaisesRegex(ValueError, "capacity"):
            demand(original, imported, 100, {(0, 0, 2): 1})
        self.assertEqual(demand(original, imported, 100, {(0, 0, 2): 2}),
                         dict(added_tracks=2, released_tracks=0, new_full_edges=1))

    def test_count_wire_but_not_vias_or_patches(self):
        text = """UNITS DISTANCE MICRONS 1000 ;
NETS 1 ;
    - n2 ( a y ) ( b x ) + USE SIGNAL
      + ROUTED met2 ( 110 120 0 ) ( * 500 )
      NEW met2 ( 110 500 ) M2M3_PR_M
      NEW met3 ( 110 500 ) ( 90 * 0 )
      NEW met3 ( 110 500 ) RECT ( -390 -150 0 150 ) ;
END NETS
"""
        self.assertEqual(centerlines(text), {"n2": 400})
        with self.assertRaisesRegex(ValueError, "unsupported segment"):
            centerlines(text.replace("90 *", "90 0"))

    def test_marker_count_and_source_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            row = ("violation type: Short\n\tsrcs: net:n1 net:t2\n"
                   "\tbbox = (2.0000, 4.0000) - (2.1400, 4.1400) on Layer met2\n")
            (root/"openroad.log").write_text("".join(
                f"[INFO DRT-0199] Number of violations = {n}.\n" for n in [4,2,0]))
            (root/"drc.rpt-1.rpt").write_text(row*2)
            (root/"drc.rpt-2.rpt").write_text("")
            (root/"drc.rpt").write_text("")
            summary, hits = markers(root)
            self.assertEqual(summary["counts"], [4,2,0])
            self.assertEqual(hits, {"n1":[1],"t2":[1]})
            (root/"drc.rpt-1.rpt").write_text(row)
            with self.assertRaisesRegex(ValueError, "count"):
                markers(root)
            (root/"drc.rpt").write_text(row)
            with self.assertRaisesRegex(ValueError, "clean"):
                markers(root)
