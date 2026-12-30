"""Check the boundary between nominal preflights and derived trials."""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import derate
from calibration import autotune

trial = runpy.run_path(str(Path(__file__).with_name("trial.py")))


class DerivedTrialTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.nominal = self.root / "build/gate/example"
        self.nominal.mkdir(parents=True)
        nominal = self.nominal
        (nominal / "routed.def").write_text(
            "DIEAREA ( 0 0 ) ( 200 100 ) ;\n - U cell + PLACED ( 90 75 ) N ;\n")
        (nominal / "ss.sdf").write_text(
            "(TIMESCALE 1ns)\n(INSTANCE U)\n"
            "(IOPATH A X (1.000000:1.000000:1.000000) (1.000000:1.000000:1.000000))\n")
        (nominal / "gate_tb.sv").write_text('../gate/example/ss.sdf')
        for file in ("cells.v", "routed.v", "timing.json", "directional.json"):
            (nominal / file).write_text(file)
        hashes = {p.name: derate.digest(p) for p in nominal.iterdir() if p.suffix in (".v", ".sv", ".json")}
        info = dict(route=str(nominal), sha256=hashes,
                    annotation={"ss": dict(sdf_sha256=derate.digest(nominal / "ss.sdf"))})
        (nominal / "manifest.json").write_text(json.dumps(info))

    def test_spatial_trials_share_derated_sdf_and_keep_nominal_inputs(self):
        original = {p: p.read_bytes() for p in self.nominal.iterdir()}
        with redirect_stdout(io.StringIO()) as output:
            derate.prepare(self.nominal, "ss", "upper", -5, [18200, 17650])
        names = output.getvalue().splitlines()
        self.assertEqual(len(names), 2)
        for period, name in zip((18200, 17650), names):
            folder = self.nominal.parent / name
            manifest = json.loads((folder / "manifest.json").read_text())
            digest = derate.digest(folder / "ss.sdf")
            self.assertIn(digest[:12], name)
            self.assertEqual(manifest["synthetic"]["changed_cells"], 1)
            self.assertEqual(manifest["annotation"]["ss"]["sdf_sha256"], digest)
            self.assertIn("0.950000", (folder / "ss.sdf").read_text())
            self.assertEqual((folder / "gate_tb.sv").read_text(), f"../gate/{name}/ss.sdf")
            self.assertEqual(json.loads((folder / "cases.json").read_text()), [["ss", period, 2]])
            self.assertNotIn("directional.json", manifest["sha256"])
        self.assertEqual(original, {p: p.read_bytes() for p in self.nominal.iterdir()})
        with self.assertRaises(FileExistsError):
            derate.prepare(self.nominal, "ss", "upper", -5, [18200])
        (self.nominal / "ss.sdf").write_text("changed")
        with self.assertRaisesRegex(ValueError, "nominal manifest"):
            derate.prepare(self.nominal, "ss", "upper", -5, [17600])

    def test_table_must_match_regenerated_calibration(self):
        apply = trial["apply_table"]
        table = self.root / "selection.json"
        rows = [dict(tag=t, period_ps=p) for t, p in [("ss", 18200), ("tt", 4800), ("ff", 3100)]]
        measured = dict(entries=rows, feasible=True, errors=[], step_ps=100, jitter_ps=5,
                        drift_ppm=1000, ocv_ppm=50000)
        with (patch.dict(apply.__globals__, ROOT=self.root),
              patch.object(autotune, "generate", return_value=measured) as generate,
              patch("launch.report", return_value={"passed": False}) as launch,
              redirect_stdout(io.StringIO())):
            table.write_text(json.dumps(dict(measured, entries=rows[1:])))
            with self.assertRaisesRegex(ValueError, "saved calibration differs"):
                apply(self.nominal, "example", table)
            self.assertFalse((self.nominal / "cases.json").exists())
            table.write_text(json.dumps(measured))
            with self.assertRaisesRegex(ValueError, "input setup or hold fails"):
                apply(self.nominal, "example", table)
            self.assertFalse((self.nominal / "cases.json").exists())
            launch.return_value = {"passed": True}
            apply(self.nominal, "example", table)
            self.assertEqual(generate.call_args.kwargs["ocv_ppm"], 50000)
            self.assertEqual(json.loads((self.nominal / "cases.json").read_text()),
                             [["tt", 4800, 2], ["ff", 3100, 2], ["ss", 18200, 2]])
            (self.nominal / "cells.v").write_text("stale")
            with self.assertRaisesRegex(ValueError, "cells.v changed"):
                apply(self.nominal, "example", table)
