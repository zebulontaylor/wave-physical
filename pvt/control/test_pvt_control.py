from hashlib import sha256
import runpy
import unittest

from analyze import (HALF_ERROR_PS, HERE, LONG, MANIFEST, REFERENCE_PS, SHORT, STRESS,
                     TAPS, UNCERTAINTY_PS, digest, first_captures, read)
from route import SOURCES


class ControlTest(unittest.TestCase):
    def test_capture_guard(self):
        table = {}
        for tap in TAPS:
            table[tap, "min"] = LONG + UNCERTAINTY_PS
            table[tap, "max"] = REFERENCE_PS - 2 * SHORT + UNCERTAINTY_PS
        self.assertEqual(first_captures(table), dict(indices=[2] * 4, margin_ps=0, resolved=True))
        table[TAPS[1], "min"] -= 1
        self.assertFalse(first_captures(table)["resolved"])
        table[TAPS[1], "min"] += 1
        table[TAPS[3], "max"] -= 1
        self.assertFalse(first_captures(table)["resolved"])

    def check_archive(self, prefix, monitor, sources, registers):
        info = read(HERE / (prefix + "results.json"))
        export = read(HERE / (prefix + "manifest.json"))
        libs = read(MANIFEST)["corners"]
        source = export["source_sha256"]
        for key, content in sources.items():
            self.assertEqual(info["inputs"][key], sha256(content).hexdigest())
            self.assertEqual(source[key], info["inputs"][key])
        for path in (MANIFEST, HERE / "pair.v", HERE / "timing.tcl", HERE / "limits.tcl", HERE / "connect.py"):
            self.assertEqual(info["sha256"][path.name], digest(path))
        self.assertEqual(info["corners"].keys(), libs.keys())
        self.assertEqual(export["annotation"].keys(), libs.keys())
        control = info["controller"]
        self.assertTrue(control["sizing"]["equivalent"])
        self.assertEqual(control["sizing"]["edited_sha256"], control["proof"]["base_sha256"])
        self.assertTrue(control["proof"]["equivalent"] and control["proof"]["routed"])
        self.assertEqual(control["proof"]["registers"], registers)
        self.assertEqual(control["proof"]["cells_sha256"], export["mapping_lib_sha256"])
        self.assertEqual(control["proof"]["edited_sha256"], export["sha256"]["routed.v"])
        self.assertEqual(info["endpoints"], dict(controller=registers - 6, probe=1, taps=4))
        self.assertEqual(set(export["tap_registers"]), {f"taps[{i}]" for i in range(4)})
        self.assertEqual(len(set(export["captures"])), 8)
        for name in ("routed.v", "routed.spef"):
            self.assertEqual(source[name], control["sha256"][name])
            self.assertEqual(monitor["sha256"][name], info["sensor"]["sha256"][name])
        for c, lib in libs.items():
            self.assertEqual(source[lib["file"]], lib["sha256"])
            annotation = export["annotation"][c]
            self.assertEqual(annotation["flops"], registers)
            self.assertGreater(annotation["cell_arcs"], annotation["conditional_arcs"])
            self.assertGreater(annotation["wires"], registers)
            self.assertRegex(annotation["sdf_sha256"], r"^[0-9a-f]{64}$")
            entries = info["corners"][c]
            self.assertEqual(set(entries), set(map(str, STRESS)))
            for row in entries.values():
                self.assertEqual(row["pulse_checks"], 2 * (registers + 5))
                if lib["in_range"]:
                    self.assertFalse(row["electrical_violations"], c)
                    self.assertGreaterEqual(min(row["slew"][1], row["capacitance"][1]), 0, c)
                    self.assertLessEqual(row["pulse_floor_ps"], REFERENCE_PS - 2 * HALF_ERROR_PS)
                    self.assertGreater(row["code_lead_ps"], 0, c)
                    for part in info["endpoints"]:
                        self.assertGreaterEqual(min(row[part].values()), 0, (part, c))
                    for port in ("rst", "recalibrate"):
                        self.assertLessEqual(max(row["inputs"][port].values()), REFERENCE_PS // 2 - HALF_ERROR_PS, c)
            if not lib["in_range"]:
                continue
            row = entries["0"]
            self.assertTrue(row["capture"]["resolved"], c)
            self.assertEqual(row["capture"]["indices"], monitor["corners"][c]["capture_cycles"])
            self.assertGreaterEqual(row["capture"]["margin_ps"], 0, c)

    def test_nine_codes(self):
        sources = {p.name: p.read_bytes() for p in SOURCES}
        self.check_archive("", read(HERE.parent / "monitor/bounds.json"), sources, 38)

    def test_eleven_codes(self):
        generate = runpy.run_path(str(SOURCES[0].parents[1] / "mixed/check.py"))["sources"]
        tables = HERE.parents[2] / "wave-eda/calibration/pvt/mixed4r"
        source = generate(read(tables / "tile_cm3100.json"))
        for design in ("tile_r3", "binary_dot"):
            self.assertEqual(source, generate(read(tables / (design + ".json"))))
        self.check_archive("mixed4r_", read(HERE.parent / "monitor/mixed4r.json"),
                           {name: text.encode() for name, text in source.items()}, 40)
