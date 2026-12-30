"""Exercise registered-core guide import and lower-metal handling without a router."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from surfing.compile_route import mixed_guides
from surfing.compile_route.test_guides import seed


class Registered(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.original = seed(self.root)
        # Keep a shell-only route on li1. Only the pulse cells expose met2 accesses.
        self.original["boundary"] = [(1000,1000,2000,5000,0)]
        graph = json.loads((self.root/"graph.json").read_text())
        master = "sky130_fd_sc_hd__example"
        graph["cells"].update(h0=[master, dict(y="boundary")], h1=[master, dict(a="boundary")])
        graph["nets"]["boundary"] = {"h0:y":"output", "h1:a":"input"}
        graph.update(topology="compiled_registered",
                     physical_kinds={i:m for i,(m,_) in graph["cells"].items()})
        (self.root/"graph.json").write_text(json.dumps(graph))
        with (self.root/"placed.def").open("a") as f:
            for i,y in enumerate((1000, 4000)):
                f.write(f" - h{i} {master} + FIXED ( 1000 {y} ) N ;\n")
        with (self.root/"cells.lef").open("a") as f:
            f.write(f"MACRO {master}\n  SIZE 1 BY 1 ;\nEND {master}\n")
        self.original["pulse"] = self.original["low"] + [
            (x,1000,x+1000,2000,2) for x in (2000,3000)
        ]
        self.original["low"] = self.original["high"] = [
            (1000,1000,2000,6000,2), (1000,5000,8000,6000,1), (7000,1000,8000,6000,2),
            (5000,1000,8000,2000,1), (5000,1000,6000,2000,2)
        ]
        (self.root/"route.guide").write_text(mixed_guides.grid.serialize(self.original))
        mixed_guides.install(self.root, "report_wire_length -global_route -summary\n")

    def test_discard_lower_edges_without_claiming_capacity(self):
        hook = (self.root/"guides.tcl").read_text()
        self.assertEqual(hook.count("-B mixed_guides.py "), 2)
        env = dict(os.environ, PYTHONHASHSEED="98", PYTHONPATH=str(Path(__file__).resolve().parents[2]))
        subprocess.run([sys.executable,"-B",self.root/"mixed_guides.py",self.root],
                       cwd=self.root.parent, env=env, check=True, capture_output=True)
        shutil.copyfile(self.root/"repaired.guide", self.root/"imported.guide")
        info = mixed_guides.verify(self.root)
        self.assertEqual(set(info["changed"]), {"high","low"})
        revised = mixed_guides.grid.parse((self.root/"repaired.guide").read_text())
        self.assertEqual(revised["boundary"], self.original["boundary"])
        for key, change in info["changed"].items():
            self.assertEqual(change["replaced_lower_steps"], 8)
            self.assertEqual(change["after"]["steps"], 4)
            self.assertTrue(all(z >= 2 for *_,z in revised[key]))
        shutil.copyfile(self.root/"route.guide", self.root/"imported.guide")
        with self.assertRaisesRegex(ValueError, "import"):
            mixed_guides.verify(self.root)

    def test_no_free_tracks(self):
        path = self.root/"capacity.tsv"
        path.write_text(path.read_text().replace("10 4", "10 10"))
        result = mixed_guides.run(self.root)
        self.assertFalse(result["changed"])
        self.assertEqual((self.root/"route.guide").read_bytes(), (self.root/"repaired.guide").read_bytes())
