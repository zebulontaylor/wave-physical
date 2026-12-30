"""Rebuild the dot comparison decks and check the saved training and test split."""

from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from surfing.compile import area, check, emit, fast
from surfing.compile.fast_search import candidate, repair, save, write_gate_map
from surfing.compile_route import route
from surfing.compile_dot import fast_dot as dot


class FastDot(unittest.TestCase):
    def test_frozen_selection(self):
        path = dot.HERE/"fast"
        report = dot.read(path/"comparison.json")
        graph = dot.read(path/"graph.json")
        plan = dot.read(path/"plan.json")
        attempts = dot.read(path/"trials.json")
        self.assertEqual([a["verdict"] for a in attempts], ["fail", "pass"])
        self.assertEqual(attempts[0]["samples_sha256"],
                         report["compact"]["placement"]["rejected"]["samples_sha256"])
        self.assertEqual(attempts[1]["name"], plan["selected"])
        self.assertEqual(attempts[1]["samples_sha256"], plan["training_samples_sha256"])
        self.assertEqual(plan["training_samples_sha256"],
                         report["repaired"]["placement"]["training_samples_sha256"])
        self.assertEqual(plan["read_ps"], report["repaired"]["placement"]["fresh"]["read_ps"])
        self.assertEqual(plan["source_graph_sha256"], emit.graph_hash(dot.read(dot.GRAPH)))
        self.assertEqual(plan["graph_sha256"], report["repaired"]["graph_sha256"])
        actual = fast.load(path/"plan.json", graph)
        self.assertEqual(actual, candidate(graph, [], "off", restore=(274, 275)).selection)
        with TemporaryDirectory() as tmp:
            save(Path(tmp)/"graph.json", graph)
            save(Path(tmp)/"plan.json", plan)
            mapping = write_gate_map(dot.read(dot.GRAPH), Path(tmp))
            self.assertEqual(mapping.read_text(), (path/"gate_map.csv").read_text())

    def test_comparison(self):
        report = dot.read(dot.HERE / "fast/comparison.json")
        bursts = dot.stimuli()
        variants = {name: (graph, options, removed) for name, graph, options, removed in dot.circuits()}
        graph, _, removed = variants["compact"]
        failure = report["compact"]["placement"]["rejected"]
        self.assertEqual(failure["verdict"], "fail")
        self.assertEqual(failure["errors"], {"driver": 1, "receiver": 1, "q": 1})
        self.assertEqual(failure["launches"], len(bursts["carry"]))
        self.assertNotIn("million_results_s", failure)
        self.assertEqual(failure["first"]["driver"]["pin"], "t276")
        self.assertEqual(failure["first"]["driver"]["reason"], "runt")
        self.assertLess(failure["first"]["driver"]["pair"]["n276"]["peak_v"][0], 1.62)
        self.assertEqual(failure["first"]["receiver"]["pin"], "pin_xrx8_one")
        self.assertIsNone(failure["q"]["read_ps"])
        self.assertEqual(failure["q"]["common_q_bands_ps"], [])
        self.assertEqual(failure["q"]["failure"], "no read inside the transient")
        fixed = repair(candidate(graph, removed, "off"), failure)
        self.assertEqual(fixed.restored, (274, 275))
        self.assertEqual(fixed.protected, ())
        self.assertEqual(report["repaired"]["restored_gates"], list(fixed.restored))
        variants["repaired"] = (graph, {"selection": fixed.selection}, removed)
        self.assertEqual(report.keys(), variants.keys())
        with TemporaryDirectory() as tmp:
            for name, (graph, options, removed) in variants.items():
                with self.subTest(circuit=name):
                    saved = report[name]
                    inv = area.inventory(graph, **options)
                    for field in ("graph_sha256", "counts", "instances", "gates", "area_um2"):
                        self.assertEqual(saved[field], inv[field])
                    self.assertEqual(saved["removed_relays"], len(removed))
                    lower, place = Path(tmp)/(name+".json"), Path(tmp)/name
                    save(lower, graph)
                    route.prepare(place, lower, dot.TRAIN, **options)
                    pre = dot.read(place/"preflight.json")
                    self.assertEqual(saved["placement_sha256"], pre["sha256"]["placement.tcl"])
                    self.assertEqual("default" in saved, name != "repaired")
                    self.assertEqual("placement" in saved, name in ("weak", "compact", "repaired"))
                    for model in ("default", "placement"):
                        if model not in saved:
                            continue
                        tests = saved[model]
                        placed = model == "placement"
                        roles = ["fresh"] if placed else ["holdout"]
                        if not placed and name in ("weak", "compact"):
                            roles.append("carry")
                        train = "carry" if placed else "train"
                        deck = emit.layout(emit.design(graph, bursts[train], period=720, **options),
                                           placement=place if placed else None)
                        if placed and name == "compact":
                            self.assertEqual(tests.keys(), {"rejected"})
                            self.assertEqual(failure["deck_sha256"], emit.metadata(deck)["deck_sha256"])
                            continue
                        self.assertEqual(tests["training_deck_sha256"], emit.metadata(deck)["deck_sha256"])
                        if placed:
                            self.assertEqual(tests["training_read_ps"], {"weak": 1950, "repaired": 1912}[name])
                        elif name in dot.REFERENCE:
                            reference = dot.read(dot.REFERENCE[name])
                            self.assertEqual(tests["training_read_ps"], reference["read_ps"])
                            self.assertEqual(tests["training_samples_sha256"], reference["samples_sha256"])
                        for role in roles:
                            row = tests[role]
                            deck = emit.layout(emit.design(graph, bursts[role], period=720, **options),
                                               placement=place if placed else None)
                            self.assertEqual(row["deck_sha256"], emit.metadata(deck)["deck_sha256"])
                            self.assertEqual(row["launches"], len(bursts[role]))
                            self.assertEqual(row["read_ps"], tests["training_read_ps"])
                            self.assertGreaterEqual(min(row["read_margin_ps"]), check.GUARD_PS)
                            self.assertEqual(row["period_ps"], 720)
                            self.assertEqual(row["cell_area_um2"], inv["cell_area_um2"])
                            self.assertEqual(row["placed_core_area_um2"], pre["placed_core_area_um2"])
                            self.assertEqual(row["million_results_s"], round(1e6/720, 6))
                            for key, size in (("cell", inv["cell_area_um2"]),
                                              ("placed", pre["placed_core_area_um2"])):
                                self.assertEqual(row["gresults_s_mm2_"+key], round(1e9/(720*size), 6))
                            start = ceil(row["read_ps"]/720)
                            self.assertEqual(row["occupied_start"], start)
                            self.assertEqual(len(row["cycles_pj"]), row["launches"])
                            cycles = row["cycles_pj"][start:]
                            self.assertEqual(row["occupied_pj"], round(sum(cycles)/len(cycles), 6))
                            self.assertEqual(row["occupied_mw"], round(1000*row["occupied_pj"]/720, 6))
