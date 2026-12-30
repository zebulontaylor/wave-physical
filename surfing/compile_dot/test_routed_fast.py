"""Check route and burst binding without running a physical job."""

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from surfing.compile import area, emit
from surfing.compile.fast_search import candidate, save
from surfing.compile_dot import routed_fast as routed
from surfing.compile_dot import fast_dot as dot


class RoutedFast(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.graph = dot.read(dot.GRAPH)
        self.rows = dot.stimuli()
        self.inv = area.inventory(self.graph, weak=True)
        self.annotation = dict(coupled=True, spef_sha256="test")
        self.audit = dict(rows=25, sites_per_row=306, placed_core_area_um2=19143.36,
                          annotation=self.annotation)
        self.path = self.root/"route_weak"
        self.path.mkdir()
        save(self.path/"audit.json", self.audit)

    def test_assignment(self):
        compact, removed = dot.compact(self.graph)
        trial = candidate(compact, removed, "off", restore=(274, 275))
        lower, plan = self.root/"graph.json", self.root/"plan.json"
        save(lower, compact)
        save(plan, trial.plan())
        self.assertEqual(routed.circuit("repaired", lower, plan), (compact, {"selection": trial.selection}))
        save(plan, candidate(compact, removed, "off").plan())
        with self.assertRaisesRegex(ValueError, "repaired"):
            routed.circuit("repaired", lower, plan)
        with self.assertRaisesRegex(ValueError, "Weak"):
            routed.circuit("weak", lower, None)

    def test_measurement_binding(self):
        design = emit.layout(emit.design(self.graph, self.rows["carry"], period=720, weak=True))
        meta = emit.metadata(design)
        meta.update(samples=100, samples_sha256="test")
        report = dict(meta, read_ps=None, q=dict(read_ps=None, fixed=False), errors={"q": 1}, verdict="fail")
        report["includes_sha256"] = {name: sha256(body.encode()).hexdigest()
                                     for name, body in design["cell_files"].items()}
        del report["pins"]
        save(self.root/"results.json", report)
        save(self.root/"meta.json", meta)
        with patch.object(routed.check, "measure", return_value=report):
            self.assertEqual(routed.remeasure(design, self.root, None), report)
            with self.assertRaisesRegex(ValueError, "read policy"):
                routed.remeasure(design, self.root, 1950)
            save(self.root/"meta.json", dict(meta, samples=101))
            with self.assertRaisesRegex(ValueError, "metadata"):
                routed.remeasure(design, self.root, None)
            save(self.root/"results.json", dict(report, verdict="pass"))
            with self.assertRaisesRegex(ValueError, "changed result"):
                routed.remeasure(design, self.root, None)

    def test_original_clock(self):
        original = emit.design(self.graph, self.rows["carry"], period=720, weak=True)
        (self.path/"source.spice").write_text(original["deck"])
        planned = SimpleNamespace(graph={"lower_sha256": sha256(dot.GRAPH.read_bytes()).hexdigest()})
        self.audit.update(counts=self.inv["counts"], cell_area_um2=self.inv["cell_area_um2"],
                          physical_cells=self.inv["instances"])
        save(self.path/"audit.json", self.audit)
        with (patch.object(routed.route, "read", return_value=planned),
              patch.object(routed.route, "verify_audit") as verify,
              patch.object(emit, "layout", side_effect=lambda d, route: dict(d, annotation=self.annotation)),
              patch.object(routed, "remeasure", return_value=self.burst("carry", False)) as measure):
            report = routed.summarize("weak", dot.GRAPH, None, self.path, self.root/"train",
                                      self.root/"fresh", period=740, high_ps=265)
            verify.assert_called_once_with(self.path, original, planned)
            replay = measure.call_args.args[0]
            self.assertEqual(replay["source"]["high_ps"], 265)
            self.assertEqual(replay["source"]["period_ps"], 740)
            self.assertEqual((report["high_ps"], report["low_ps"]), (265, 475))
            self.assertNotEqual(replay["deck"], original["deck"])

    def burst(self, role, passed):
        rows = self.rows[role]
        return dict(source=dict(period_ps=740, words=[word for word, _ in rows]),
                    expected=[answer for _, answer in rows], read_ps=1950 if passed else None,
                    q=dict(margin_ps=[40, 50]), first={}, errors={} if passed else {"q": 1},
                    verdict="pass" if passed else "fail", cells=self.inv["counts"],
                    graph_sha256=self.inv["graph_sha256"], includes_sha256={"weak.spice": "test"},
                    deck_sha256="test", samples=100, samples_sha256="test", ngspice="test",
                    energy_pj=600, inputs_at_half_supply={})

    def test_qualification(self):
        train = self.burst("carry", True)
        fresh = self.burst("fresh", True)
        energy = dict(occupied_pj=44, cycles_pj=[44]*12, occupied_start=3)
        with (patch.object(routed, "audited_route", return_value=(self.audit, self.inv)),
              patch.object(emit, "layout", side_effect=lambda d, route: dict(d, annotation=self.annotation)),
              patch.object(routed, "remeasure") as measure,
              patch.object(routed, "record", return_value=energy) as record):
            args = ("weak", dot.GRAPH, None, self.path, self.root/"train", self.root/"fresh", 740)
            for failed in ("training", "fresh"):
                measure.side_effect = [self.burst("carry", False)] if failed == "training" else [
                    train, self.burst("fresh", False)]
                result = routed.summarize(*args)
                self.assertEqual(result["verdict"], "fail")
                self.assertEqual(result[failed]["errors"], {"q": 1})
                self.assertEqual("fresh" in result, failed == "fresh")
                self.assertNotIn("occupied_mw", result[failed])
                self.assertNotIn("million_results_s", result[failed])
                record.assert_not_called()
            measure.side_effect = [train, fresh]
            result = routed.summarize(*args)
            self.assertEqual(result["verdict"], "pass")
            self.assertEqual((result["high_ps"], result["low_ps"]), (370, 370))
            self.assertEqual(result["fresh"]["launches"], 12)
            self.assertEqual(result["fresh"]["gresults_s_mm2_placed"], round(1e9/(740*19143.36), 6))
            for call, role, delay in zip(measure.call_args_list[-2:], ("carry", "fresh"), (None, 1950)):
                design, _, read_ps = call.args
                self.assertEqual(read_ps, delay)
                self.assertEqual(design["source"]["period_ps"], 740)
                self.assertEqual(design["source"]["words"], [word for word, _ in self.rows[role]])
            measure.side_effect = [train, fresh]
            result = routed.summarize(*args, high_ps=265)
            self.assertEqual((result["high_ps"], result["low_ps"]), (265, 475))
            for call in measure.call_args_list[-2:]:
                self.assertEqual(call.args[0]["source"]["high_ps"], 265)
            measure.side_effect = [train, dict(fresh, includes_sha256={})]
            with self.assertRaisesRegex(ValueError, "models changed"):
                routed.summarize(*args)
            self.annotation = dict(self.annotation, spef_sha256="different")
            with self.assertRaisesRegex(ValueError, "SPEF"):
                routed.summarize(*args)
