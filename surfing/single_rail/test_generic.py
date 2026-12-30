"""Test generic search, proof selection and the route-to-qualification handoff."""

import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import networkx as nx

from surfing.single_rail import generic, generic_physical, generic_proof, generic_tune, map as mapper
from surfing.wires.report import digest


class SearchTest(unittest.TestCase):
    def test_dynamic_ports_and_bypass(self):
        graph = nx.DiGraph([(0, 3), (3, 4), (4, 5), (1, 5)])
        graph.add_node(2)
        gates = {3: ("inv_1", {"A": 0}), 4: ("inv_1", {"A": 3}),
                 5: ("xor2_1", {"A": 4, "B": 1})}
        interface = dict(inputs=["i0", "i1", "i2"], outputs=["o0"], unused_inputs=["i2"])
        assignment = {0: 0, 1: 0, 2: 0, 3: 0, 4: 0, 5: 1}
        design = generic.assemble(graph, gates, [0, 1, 2], [5], interface, 2, assignment)
        self.assertEqual(design["unused_inputs"], ["i2"])
        self.assertEqual(generic_proof.check(design), [2, 1])
        self.assertEqual([b["depth"] for b in design["banks"]], [2, 1])
        for word in range(8):
            bits = mapper.evaluate(design, word, nets=True)
            self.assertEqual(bits["o0"], (word ^ (word >> 1)) & 1)
        with self.assertRaisesRegex(ValueError, "port widths"):
            generic.assemble(graph, gates, [0, 1, 2], [5], dict(interface, outputs=[]), 2, assignment)

    def test_weights_and_invalid_estimates(self):
        metrics = dict(period_ps=100, area_um2=3, energy_pj=4)
        self.assertEqual(generic.score(metrics), 120000)
        self.assertEqual(generic.score(metrics, (0, 1, 1)), 12)
        for weights in ((1, 2), (0, 0, 0), (1, -1, 0), (1, 1, float("nan"))):
            with self.assertRaises(ValueError):
                generic.score(metrics, weights)
        with self.assertRaises(ValueError):
            generic.score(dict(metrics, energy_pj=float("inf")))

    def test_diverse_beam(self):
        candidates = [generic._Candidate({}, dict(cut_sha256=cut, cells_sha256=key, score=score))
                      for cut, key, score in (("a", "1", 5), ("b", "2", 6), ("a", "3", 4))]
        self.assertEqual(generic._beam(candidates, 2), [candidates[2], candidates[1]])
        self.assertEqual(generic._beam(candidates, 3)[-1], candidates[0])


class QualificationTest(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.out = Path(work.name)
        self.rtl = self.out / "source.v"
        self.rtl.write_text("module top(input x, output y); assign y = ~x; endmodule\n")
        lib = self.out / mapper.TT
        lib.write_text("library")
        self.candidate = self.out / "candidate_0"
        self.candidate.mkdir()
        mapped = self.candidate / "mapped.v"
        mapped.write_text("mapped network")
        (self.candidate / "interface.json").write_text("{}")
        proof = dict(sha256={"mapped.v": digest(mapped)})
        search = dict(shortlist=[dict(path=self.candidate.name, proof=proof)],
                      rtl_sha256={str(self.rtl): digest(self.rtl)},
                      liberty=str(lib), liberty_sha256=digest(lib), interface={},
                      options=dict(weights=generic.WEIGHTS), physical=None, qualification=[], winner=None)
        (self.out / "search.json").write_text(json.dumps(search))
        # Use the same directory for both ranks. Only the stop condition is under test.
        route = patch.object(generic_physical, "run", return_value=dict(ranked=[str(self.candidate)] * 2))
        self.route = route.start()
        self.addCleanup(route.stop)

    def test_resume_requires_unchanged_sources_and_mapping(self):
        self.rtl.write_text("changed")
        with self.assertRaisesRegex(ValueError, "input changed"):
            generic.physical(self.out)
        self.route.assert_not_called()

    def test_stale_mapping_stops_before_routing(self):
        (self.candidate / "mapped.v").write_text("changed")
        with self.assertRaisesRegex(ValueError, "mapping changed"):
            generic.physical(self.out)
        self.route.assert_not_called()

    def test_route_alone_cannot_win(self):
        with patch.object(generic_tune, "run") as tune:
            result = generic.physical(self.out, qualify=False)
        self.assertIsNone(result["winner"])
        tune.assert_not_called()

    def test_held_out_failure_ends_search(self):
        failure = dict(passed=False, schedule_sha256="frozen", error="holdout failed")
        with patch.object(generic_tune, "run", return_value=failure) as tune:
            result = generic.physical(self.out)
        tune.assert_called_once()
        self.assertIsNone(result["winner"])
        self.assertEqual(result["qualification"], [failure])

    def test_retry_before_freeze(self):
        first = dict(passed=False, error="training failed")
        second = dict(passed=True, schedule_sha256="frozen", period_ps=1000)
        with patch.object(generic_tune, "run", side_effect=[first, second]) as tune:
            result = generic.physical(self.out)
        self.assertEqual(tune.call_count, 2)
        self.assertEqual(result["winner"], second)
        self.assertEqual(result["qualification"], [first, second])
        self.assertEqual(json.loads((self.out / "search.json").read_text()), result)


@unittest.skipUnless(os.getenv("SKY130HD") and all(shutil.which(tool) for tool in
                     ("yosys", "yosys-abc", "sta")), "requires SKY130HD, Yosys, ABC and OpenSTA")
class RTLTest(unittest.TestCase):
    def test_fallback_and_per_lowering_unused_inputs(self):
        # Truncation cancels b in modulo-2 arithmetic. ABC can remove its
        # loads while a compressor lowering still wires b into the sum.
        with TemporaryDirectory() as tmp:
            src, out = Path(tmp) / "one.sv", Path(tmp) / "compile"
            src.write_text("module one(input a, b, output z); assign z = a+b+b; endmodule\n")
            report = generic.compile_rtl(out, [src], "one", banks=(1,), shortlist=2, rounds=0)
            self.assertIsNone(report["winner"])
            self.assertEqual(len(report["shortlist"]), 2)
            for entry in report["shortlist"]:
                folder = out / entry["path"]
                design = json.loads((folder / "design.json").read_text())
                ports = json.loads((folder / "interface.json").read_text())
                self.assertEqual(ports["unused_inputs"], design["unused_inputs"])
                self.assertEqual(entry["proof"]["sha256"]["mapped.v"], digest(folder / "mapped.v"))
                for word in range(4):
                    self.assertEqual(mapper.evaluate(design, word, nets=True)["o0"], word & 1)
            with self.assertRaises(FileExistsError):
                generic.compile_rtl(out, [src], "one")

    def test_proof_rejection_preserves_failed_candidate(self):
        with TemporaryDirectory() as tmp:
            src, out = Path(tmp) / "kernel.sv", Path(tmp) / "compile"
            src.write_text("module kernel(input [2:0] x, output y); assign y = ^x; endmodule\n")
            prove = generic_proof.prove
            seen = []

            def reject_first(folder, *args, **kwargs):
                seen.append(digest(folder / "mapped.v"))
                if len(seen) == 1:
                    raise ValueError("injected proof failure")
                return prove(folder, *args, **kwargs)

            with patch.object(generic_proof, "prove", side_effect=reject_first):
                result = generic.compile_rtl(out, [src], "kernel", banks=(1, 2), lowerings=["abc"],
                                             rewrites=0, rounds=0, shortlist=1)
            failed, = result["rejected"]
            kept, = result["shortlist"]
            self.assertEqual(failed["error"], "injected proof failure")
            self.assertEqual(digest(out / failed["path"] / "mapped.v"), seen[0])
            self.assertEqual(digest(out / kept["path"] / "mapped.v"), seen[1])
            self.assertEqual(kept["path"], "candidate_0")
            self.assertNotEqual(seen[0], seen[1])
