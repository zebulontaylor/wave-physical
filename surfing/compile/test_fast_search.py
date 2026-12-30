"""Exercise per-gate timing, relay bypass and fixed-read validation."""

from collections import Counter
from contextlib import redirect_stdout
from copy import deepcopy
import csv
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.compile import emit, fast, fast_search
from surfing.compile.fast_compact import compact, signature
from surfing.compile.test_fast_select import gate, graph


def example():
    g = dict(name="bypass", inputs=[0, 1], depth=3, outputs=[5], output_invert=[True],
             nodes=[gate(2, 1, "sbuf", 0), gate(3, 1, "sbuf", 1),
                    gate(4, 2, "sand", 2, 3), gate(5, 3, "sbuf", 4)])
    g["nodes"][0]["invert"] = [True]
    g["nodes"][2]["invert"] = [True, True]
    return g


class Bypass(unittest.TestCase):
    def test_gate_map_preserves_source_order_and_checks_selected_gates(self):
        g = example()
        trial = fast_search.candidate(*compact(g), "off")
        plan = dict(trial.plan(), source_graph_sha256=emit.graph_hash(g))
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            fast_search.save(out/"graph.json", trial.graph)
            fast_search.save(out/"plan.json", plan)
            path = fast_search.write_gate_map(g, out)
            with path.open(newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual([r["original_id"] for r in rows], ["2", "3", "4", "5"])
            self.assertEqual([r["physical_id"] for r in rows], ["", "2", "3", "4"])
            self.assertEqual([r["fast_mode"] for r in rows], ["bypassed", "off", "recharge", "recharge"])
            self.assertEqual(rows[2]["reason"], plan["decisions"][3]["reason"])
            for field, value in (("op", "sbuf"), ("level", 3)):
                changed = deepcopy(trial.graph)
                changed["nodes"][1][field] = value
                fast_search.save(out/"graph.json", changed)
                fast_search.save(out/"plan.json", dict(plan, graph_sha256=emit.graph_hash(changed)))
                with self.assertRaisesRegex(ValueError, "physical gate mismatch"):
                    fast_search.write_gate_map(g, out)

    def test_relabel_swapped_rails_without_removing_a_level(self):
        g = example()
        original = deepcopy(g)
        result, removed = compact(g)
        self.assertEqual(removed, [2])
        self.assertEqual(result["relay_edges"], [[3, 0]])
        self.assertEqual(result["nodes"][1]["invert"], [False, True])
        self.assertEqual(g, original)
        self.assertEqual(compact(g, "chains"), (g, []))
        self.assertEqual(signature(g), signature(result))
        for w in range(4):
            self.assertEqual(emit.evaluate(g, w)[1], emit.evaluate(result, w)[1])
        for edges in ([], [[3, 1]], [[3, 0], [3, 0]]):
            with self.assertRaises(ValueError):
                emit.levels(dict(result, relay_edges=edges))
        with self.assertRaisesRegex(ValueError, "single relay pass"):
            compact(result)

    def test_reject_stale_or_incompatible_assignment(self):
        g = example()
        trial = fast_search.candidate(g, [], "off")
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"plan.json"
            fast_search.save(path, trial.plan())
            self.assertEqual(fast.load(path, g), trial.selection)
            with self.assertRaisesRegex(ValueError, "different graph"):
                fast.load(path, dict(g, output_invert=[False]))
        with self.assertRaisesRegex(ValueError, "cover"):
            fast.validate(g, {2: "off"})
        with self.assertRaisesRegex(ValueError, "unsupported"):
            fast.validate(g, {**trial.selection, 3: "weak"})

    def test_each_static_instance_loses_its_pin_and_keeps_both_rails(self):
        g = example()
        trial = fast_search.candidate(g, [], "off")
        rows = [(i, emit.evaluate(g, i)[1]) for i in range(4)]
        d = emit.layout(emit.design(g, rows, selection=trial.selection))
        self.assertIn("Xg2 n0 t0 t2 n2 vdd sbuf_static", d["deck"])
        self.assertEqual(d["pins"]["leaves"], [["f0", "f1"], [], ["f4"], ["f5"]])
        for i in [2, 3]:
            self.assertNotIn(f"v(f{i})", d["deck"])
            self.assertIn(f"v(t{i})", d["deck"])
            self.assertIn(f"v(n{i})", d["deck"])


class Search(unittest.TestCase):
    def test_dot_runt_restores_only_nearest_static_drivers(self):
        surfing = Path(__file__).resolve().parents[1]
        source = surfing/"compile_route/evidence/partition/dot4_wave.json"
        g = json.loads(source.read_text())
        bursts = surfing/"compile_dot/fast"
        carry = emit.vectors(bursts/"carry.hex")
        fresh = emit.vectors(bursts/"fresh.hex")
        calls = []

        def burst(trial, rows, folder, period, read=None, *, placement):
            self.assertEqual(period, 720)
            self.assertTrue((placement/"preflight.json").is_file())
            self.assertEqual([emit.evaluate(trial.graph, w)[1] for w, _ in rows],
                             [expected for _, expected in rows])
            calls.append((trial, rows, read, placement))
            folder.mkdir()
            fast_search.save(folder/"intervals.json", {"occupied_pj": 1})
            result = dict(verdict="pass", errors={}, first={}, energy_pj=3, read_ps=1912,
                          samples_sha256="samples", annotation={"model": "placement"},
                          includes_sha256={}, source={"period_ps": period}, q={"margin_ps": [50, 50]},
                          expected=[y for _, y in rows], cells=trial.inventory["counts"],
                          graph_sha256=emit.graph_hash(trial.graph))
            if len(calls) == 1:
                result.update(verdict="fail", errors={"driver": 1, "receiver": 1, "q": 1},
                              first={"driver": dict(pin="t276", reason="runt"),
                                     "receiver": dict(pin="pin_xrx8_one", reason="runt")})
            return result

        with TemporaryDirectory() as tmp, patch.object(fast_search, "run_burst", burst), redirect_stdout(StringIO()):
            out = Path(tmp)/"search"
            self.assertTrue(fast_search.search(g, carry, [fresh], out, bypass=True, placement_rc=True))
            plan = json.loads((out/"plan.json").read_text())
            with (out/"gate_map.csv").open(newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(Counter(r["fast_mode"] for r in rows),
                             Counter(bypassed=28, off=86, recharge=14, weak=114))
            self.assertEqual(plan["restored_gates"], [274, 275])
            self.assertEqual(plan["protected_gates"], [])
            self.assertEqual(plan["selected"], "trial_1")
            self.assertEqual(len(calls), 3)
            initial, repaired, held = calls
            self.assertEqual([(rows, read) for _, rows, read, _ in calls],
                             [(carry, None), (carry, None), (fresh, 1912)])
            self.assertNotEqual(initial[3], repaired[3])
            self.assertEqual(held[3], repaired[3])
            self.assertEqual(held[0], repaired[0])
            for trial, off in ((initial[0], 88), (repaired[0], 86)):
                self.assertEqual(trial.profile, "off")
                self.assertEqual(len(trial.removed), 28)
                self.assertEqual(trial.inventory["cell_area_um2"], 9721.824)
                self.assertEqual(Counter(trial.selection.values()),
                                 Counter(off=off, weak=114, recharge=100-off))
            before, after = initial[0].selection, repaired[0].selection
            self.assertEqual({i for i in before if before[i] != after[i]}, {274, 275})
            self.assertEqual(initial[0].graph, repaired[0].graph)

    def test_restore_only_the_failed_cone(self):
        g = dict(graph(), name="shared")
        initial = fast_search.candidate(g, [], "off")
        called = []

        def simulate(trial, rows, folder, period):
            called.append(trial.protected)
            passed = trial.protected == (9,)
            return dict(verdict="pass" if passed else "fail", errors={} if passed else {"gap": 1},
                        first={} if passed else {"gap": dict(pin="pin_xg9_at")},
                        energy_pj=3, read_ps=1000, samples_sha256="samples")

        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()):
            _, trial, _, _ = fast_search.train([initial, initial], [], Path(tmp), 720, 2, simulate)
            self.assertEqual(called, [(), (9,)])
            self.assertEqual({i for i, v in trial.selection.items() if v == "off"}, {3, 5})
            self.assertIsNone(fast_search.repair(trial, {"first": {"phase": {"pin": "f9"}}}))

    def test_holdout_failure_does_not_select_another_plan(self):
        g = example()
        rows = [(w, emit.evaluate(g, w)[1]) for w in range(4)]
        calls = []

        def burst(trial, rows, folder, period, read=None, *, placement):
            calls.append((trial.selection, read))
            self.assertTrue((placement/"preflight.json").exists())
            return dict(verdict="pass" if read is None else "fail", errors={} if read is None else {"q": 1},
                        first={}, energy_pj=3, read_ps=1000, samples_sha256="s", annotation={"x": 1},
                        includes_sha256={"weak": "same"})

        with TemporaryDirectory() as tmp, patch.object(fast_search, "run_burst", burst), redirect_stdout(StringIO()):
            path = Path(tmp)/"run"
            with self.assertRaisesRegex(ValueError, "disjoint"):
                fast_search.search(g, rows, [rows[:2]], path)
            passed = fast_search.search(g, rows[:2], [rows[2:]], path, profiles=["off"], placement_rc=True)
            self.assertFalse(passed)
            self.assertEqual(calls, [(calls[0][0], None), (calls[0][0], 1000)])
            self.assertEqual(json.loads((path/"plan.json").read_text())["read_ps"], 1000)
            self.assertFalse((path/"summary.json").exists())

    def test_metrics_reject_failed_or_unrelated_runs(self):
        inv = dict(cell_area_um2=1000, counts={"sand": 5}, graph_sha256="graph")
        r = dict(verdict="pass", errors={}, cells=inv["counts"], graph_sha256="graph",
                 source=dict(period_ps=500), expected=[1, 2], read_ps=750, q=dict(margin_ps=[65, 45]),
                 energy_pj=10)
        m = fast_search.metrics(r, inv, 4, 2000)
        self.assertEqual((m["occupied_mw"], m["burst_pj_per_result"]), (8, 5))
        self.assertEqual((m["gresults_s_mm2_placed"], m["gresults_s_mm2_cell"]), (1000, 2000))
        for bad in (dict(r, errors={"q": 1}), dict(r, graph_sha256="bad"), dict(r, cells={})):
            with self.assertRaises(ValueError):
                fast_search.metrics(bad, inv)
