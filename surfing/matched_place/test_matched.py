"""Check the placed-only optimizer and optional extracted evidence."""

from collections import Counter
from hashlib import sha256
import json
import unittest

from surfing.grouping.group import Placement
from surfing.grouping.place import Rows
from surfing.matched_place.estimate import plan
from surfing.matched_place.place import objectives, optimize
from surfing.matched_place.preview import PREVIEW
from surfing.matched_place.profile import BASE, HERE, BURST, profile
from surfing.matched_place.routed import MATCHED, compare


def archived(name):
    return json.loads((HERE/name).read_text())


class MatchedChecks(unittest.TestCase):
    def test_prediction_covers_every_sink(self):
        reference = archived("reference.json")
        self.assertEqual(len(reference["residual_ps"]), 534)
        audit = archived("plan.json")
        for model in ("raw", "inset_fit"):
            self.assertEqual(audit[model]["projected_abs_residual_ps"]["n"], 534)
            for control in ("tight", "matched"):
                self.assertEqual(audit[model][control]["data_pair_abs_diff_ff"]["n"], 306)

    def test_coupled_comparisons(self):
        route = archived("routed.json")
        for period in (560, 600, 640):
            reports = archived(f"evidence/compare{period}.json")
            full = archived(f"evidence/matched{period}_coupled.json")
            baseline = archived(("evidence/" if period == 560 else "../compact_rc/evidence/") +
                                f"tight{period}_coupled.json")
            self.assertEqual(baseline["samples_sha256"], reports["tight"]["samples_sha256"])
            self.assertEqual(baseline["source"], full["source"])
            self.assertEqual(baseline["includes_sha256"], full["includes_sha256"])
            self.assertEqual(baseline["annotation"]["spef_sha256"], route["tight"]["spef_sha256"])
            self.assertEqual(full["samples_sha256"], reports["matched"]["samples_sha256"])
            self.assertEqual(full["annotation"]["spef_sha256"], route["matched"]["spef_sha256"])
            self.assertEqual(full["source"]["period_ps"], period)
            self.assertTrue(full["annotation"]["coupled"])
            self.assertEqual(full["coverage"]["gate_input_pairs"], 534)
            self.assertEqual(full["verdict"], "pass" if period == 640 else "fail")
            for stats in reports.values():
                self.assertFalse(stats["incomplete_sinks"])
                self.assertEqual(stats["abs_ref_residual_ps"]["n"], 534)

    def test_local_boundary_exchange(self):
        rows = archived("evidence/probe.json")
        crossings = rows["full_crossings"]
        self.assertGreater(crossings["original"]["output_low_ps"], crossings["matched"]["output_low_ps"])
        for name in ("original", "matched", "data", "assist", "wires"):
            self.assertEqual(rows[name]["pulses"], 6)
            self.assertEqual(len(rows[name]["reset_v"]), 5)
            self.assertEqual(rows[name]["reset_v"][2] < .18, name in ("original", "assist", "data"))

    @unittest.skipUnless((BURST/"trace.raw").exists(), "needs reference raw trace")
    def test_reference_trace(self):
        self.assertEqual(profile(), archived("reference.json"))

    @unittest.skipUnless((BASE/"placed.def").exists(), "needs dot4_tight")
    def test_arc_signals(self):
        terms = list(objectives(Placement(BASE).graph, archived("reference.json")))
        self.assertEqual(Counter(x[0] for x in terms), {0: 306, 1: 43, 2: 16, 3: 534})
        pair = [k for t, _, _, k in terms if t == 3 and k[0] == "t187"]
        self.assertEqual(len(pair), 2)
        self.assertTrue(all(names[:3] == ["t187", "n187", "p0_3_l1"] for names in pair))
        self.assertTrue(all(names[3].startswith("p0_4_l") for names in pair))

    @unittest.skipUnless((BASE/"placed.def").exists(), "needs dot4_tight")
    def test_deterministic_site_moves(self):
        original, layout = Placement(BASE), Placement(BASE)
        optimize(layout)
        self.assertEqual(sha256(layout.tcl().encode()).hexdigest(),
                         archived("plan.json")["placement_tcl_sha256"])
        self.assertEqual(original.graph, layout.graph)
        self.assertEqual(original.fixed, layout.fixed)
        self.assertEqual(original.ports, layout.ports)
        for name, pos in original.instances.items():
            other = layout.instances[name]
            self.assertEqual(pos[2] in ("FN", "S"), other[2] in ("FN", "S"))
            if name in layout.fixed or name.startswith(("cpad", "xtx", "xrx", "xb")):
                self.assertEqual(pos, other)
        for row in Rows(layout).row.values():
            self.assertFalse(any(b[0]-a[1] == 460 for a, b in zip(row, row[1:])))

    @unittest.skipUnless((PREVIEW/"placed.def").exists(), "needs placement preview")
    def test_no_route_predictions(self):
        self.assertEqual(plan(), archived("plan.json"))

    @unittest.skipUnless((MATCHED/"audit.json").exists() and (PREVIEW/"placed.def").exists(),
                         "needs the paired extractions")
    def test_routed_evidence(self):
        self.assertEqual(compare(), archived("routed.json"))


if __name__ == "__main__":
    unittest.main()
