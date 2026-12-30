"""Check atomic rerouting, shared capacity and replay without invoking OpenROAD."""

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

from surfing.compile_route import guides, ripup
from surfing.compile_route.test_guides import seed
from surfing.wires.report import digest as digest_file

SCIPY = importlib.util.find_spec("scipy") is not None


class Replay(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.routes = seed(self.root)

    def verify_hook(self, module):
        script = module.install(self.root,"report_wire_length -global_route -summary\n")
        self.assertIn("source guides.tcl",script)
        marker = Path(module.__file__).name
        self.assertEqual((self.root/"guides.tcl").read_text().count(f"-B {marker} "),2)
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[2]),
                   PYTHONHASHSEED="348", OPENBLAS_NUM_THREADS="1")
        subprocess.run([sys.executable,"-B",self.root/marker,self.root],
                       cwd=self.root.parent,env=env,capture_output=True,check=True)
        shutil.copyfile(self.root/"repaired.guide",self.root/"imported.guide")
        row = module.verify(self.root)
        self.assertEqual(row,json.loads(json.dumps(row)))
        self.assertEqual(row["changed"],{})
        self.assertEqual((self.root/"route.guide").read_bytes(),(self.root/"repaired.guide").read_bytes())
        (self.root/"imported.guide").write_text(guides.grid.serialize({"high":self.routes["high"]}))
        with self.assertRaisesRegex(ValueError,"import"):
            module.verify(self.root)

    def test_no_detour(self):
        self.verify_hook(ripup)

    @unittest.skipUnless(SCIPY,"batch routing needs SciPy")
    def test_batch_no_detour(self):
        from surfing.compile_route import ripup_batch
        self.verify_hook(ripup_batch)

    def test_reject_overflow_and_missing_terminal_inventories(self):
        filename = self.root/"capacity.tsv"
        before = filename.read_text()
        filename.write_text(before.replace("10 4","10 11",1))
        with self.assertRaisesRegex(ValueError,"overflow"):
            ripup.solve(self.root)
        filename.write_text(before)
        del self.routes["high"]
        (self.root/"route.guide").write_text(guides.grid.serialize(self.routes))
        with self.assertRaisesRegex(ValueError,"inventory"):
            ripup.solve(self.root)


@unittest.skipUnless(SCIPY,"batch routing needs SciPy")
class Atomic(unittest.TestCase):
    def test_capacity_exchange_requires_both_signals(self):
        from surfing.compile_route.ripup_batch import select

        def path(start,stop):
            return ripup.PathTree.make({(x,0,3) for x in range(start,stop+1)},
                                       {(x,0,3) for x in range(start,stop)},6900)

        # Test the integer capacity constraints in isolation. Only the second
        # net can release the two occupied edges requested by the first.
        before = {"a":path(0,42),"b":path(42,44)}
        options = [("a",path(42,44)), ("b",path(0,4))]
        solver = ripup.Solver.__new__(ripup.Solver)
        solver.trees = before
        solver.weights = [0,1,0,0]
        solver.rows = {n:dict(sinks=["sink"]) for n in before}
        solver.free = {e:0 for t in before.values() for e in t.edges}
        solver.family = dict(a="spine",b="spine")
        solver.peers = {}
        solver.ceilings = solver.distribution(before)
        self.assertEqual(select(solver,options[:1])[0],[])
        self.assertEqual(select(solver,options)[0],options)
        # An extra claim on an unrelated occupied track remains infeasible.
        options[1] = ("b",path(44,47))
        self.assertEqual(select(solver,options)[0],[])


class Saved(unittest.TestCase):
    root = Path(__file__).resolve().parent
    evidence = root/"evidence"/"ripup"

    def test_saved_budgets(self):
        for name in ("tx2","tx2weak","dot4_folded","cut2_folded","add8_wave_guides",
                     "rv32_guides","rv32_feedback"):
            row = json.loads((self.evidence/f"{name}.json").read_text())
            for filename,ref in row["solver_sha256"].items():
                self.assertEqual(digest_file(self.root/filename),ref)
            entries = row["policies"]
            old = entries["original"]
            self.assertEqual(old["global_guide_sha256"],row["input_sha256"]["route.guide"])
            for policy,mode in entries.items():
                self.assertGreaterEqual(mode["minimum_spare"],0)
                self.assertEqual(mode["total_nets"],old["total_nets"])
                self.assertEqual(len(mode["over_50"]),mode["core"]["over_50_ff"])
                self.assertLessEqual(mode["core"]["over_50_ff"],old["core"]["over_50_ff"])
                self.assertLessEqual(mode["core"]["total_ff"],old["core"]["total_ff"])
                for family,metrics in mode["families"].items():
                    for meter in ("peak_ff","fitted_peak_ff"):
                        self.assertLessEqual(metrics[meter],old["families"][family][meter])
                    self.assertEqual(metrics["peak_ff"],row["witness_ff"][metrics["peak"]][policy])
            if name=="add8_wave_guides":
                self.assertEqual(entries["batch"]["changes"],0)
            if name.startswith("rv32"):
                self.assertLess(entries["batch"]["core"]["over_50_ff"],old["core"]["over_50_ff"])

    @unittest.skipUnless(SCIPY,"batch routing needs SciPy")
    def test_nonempty_batch_replay(self):
        from surfing.compile_route import ripup_batch
        row = json.loads((self.evidence/"tx2.json").read_text())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            with tarfile.open(self.evidence/"controls.tar.xz") as archive:
                for name,expected in row["input_sha256"].items():
                    (path/name).write_bytes(archive.extractfile(f"./tx2/{name}").read())
                    self.assertEqual(digest_file(path/name),expected)
            ripup_batch.install(path,"report_wire_length -global_route -summary\n")
            env = dict(os.environ, PYTHONPATH=str(self.root.parents[1]), PYTHONHASHSEED="128",
                       OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
            subprocess.run([sys.executable,"-B",path/"ripup_batch.py",path],cwd=tmp,env=env,
                           check=True,capture_output=True)
            shutil.copyfile(path/"repaired.guide",path/"imported.guide")
            report = ripup_batch.verify(path)
            self.assertEqual(len(report["changed"]),row["policies"]["batch"]["changes"])
            self.assertEqual(digest_file(path/"repaired.guide"),
                             row["policies"]["batch"]["global_guide_sha256"])


if __name__ == "__main__":
    unittest.main()
