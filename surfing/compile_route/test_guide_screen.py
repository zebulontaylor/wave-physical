"""Exercise both arms of the Tcl hook on real guides without rerouting."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest

from surfing.compile_route import execute, guide_screen


class Screening(unittest.TestCase):
    def test_thresholds(self):
        for invalid in (False, 0, -1, float("inf"), float("nan")):
            self.assertRaises(ValueError, guide_screen.check_limit, invalid)
        rows = [dict(net="a", estimated_ff=40, guide_ff=54, steps=50),
                dict(net="b", estimated_ff=5, guide_ff=50, steps=40),
                dict(net="c", estimated_ff=7, guide_ff=51, steps=45)]
        result = guide_screen._summary(rows, 50)
        self.assertEqual(result["flagged"], 1)
        self.assertEqual(result["worst"][0]["net"], "c")
        # The absolute threshold alone must not disqualify a short wire.
        self.assertEqual(guide_screen._summary(rows, 50)["guide_peak_ff"], 54)
        self.assertEqual(guide_screen._summary(rows, 51)["flagged"], 0)

    @unittest.skipUnless(shutil.which("tclsh"), "Tcl interpreter required")
    def test_stop_before_detailed_route_or_continue(self):
        root = Path(__file__).resolve().parents[2]
        evidence = root/"surfing/compile_io/evidence/routes"
        env = dict(os.environ, WIRE_PYTHON=sys.executable, PYTHONPATH=str(root))
        with TemporaryDirectory() as work:
            path = Path(work)
            # No detailed metal, extraction, RC, or audit files are available.
            files = ("preflight.json", "placement.tcl", "graph.json", "cells.lef", "placed.def", "route.guide")
            with tarfile.open(evidence/"rv32_exec.tar.xz") as archive:
                for name in files:
                    (path/name).write_bytes(archive.extractfile("rv32_exec/"+name).read())
            script = 'proc detailed_route {args} {puts "entered DRT"}\ndetailed_route -no_pin_access -verbose 1\n'
            for limit, status in [(150, 0), (50, guide_screen.REJECT)]:
                hook = guide_screen.install(path, script, limit)
                (path/"hook.tcl").write_text(hook)
                run = subprocess.run(["tclsh", "hook.tcl"], cwd=path, env=env, text=True, capture_output=True)
                self.assertEqual(run.returncode, status, run.stderr)
                self.assertEqual("entered DRT" in run.stdout, not status)
                if status:
                    state = dict(status="failed", phase="openroad", exit_code=status,
                                 failure_type="DetourError", detour_limit_ff=limit,
                                 screen=guide_screen.verify(path, limit))
                    self.assertEqual(state["screen"]["flagged"], 8)
                    execute._save(path, state)
                    self.assertTrue(execute.retryable(path))
                    (path/"detour_screen.json").write_text(json.dumps({}))
                    self.assertRaises(ValueError, execute.retryable, path)
                (path/"detour_screen.json").unlink()


if __name__ == "__main__":
    unittest.main()
