"""Exercise wave routing selection and audit without a physical job."""

import json
import os
from pathlib import Path
import shutil
import tarfile
from tempfile import TemporaryDirectory
import unittest

from surfing.single_rail import route, wave_route
from surfing.single_rail.map import TT


class WaveRouteTest(unittest.TestCase):
    def test_critical_data_and_pulse_pairs(self):
        relays = {
            "a": dict(stage=1, pins=dict(E="e0", FAST="f0")),
            "b": dict(stage=1, pins=dict(E="e1", FAST="f1")),
        }
        profile = {
            "a": dict(setup_ps=900, clear_ps=910, hold_ps=15, lead_ps=50, tail_ps=50,
                      setup_path=["shared", "carry"], clear_path=["shared", "carry"],
                      hold_path=["shared", "early"]),
            "b": dict(setup_ps=400, clear_ps=430, hold_ps=30, lead_ps=30, tail_ps=30,
                      setup_path=["other"], clear_path=["other"], hold_path=["shared", "short"]),
        }
        choice = wave_route._select(relays, profile, {}, {}, 1, 1)
        self.assertEqual(choice["data_nets"], ["carry"])
        self.assertEqual(choice["protected_hold_nets"], ["shared", "short"])
        self.assertEqual(choice["pulse_pairs"], [["e0", "f0"]])
        rc = {net: dict(coupling_ff=1) for net in ("e0", "e1", "f0", "f1", "carry", "other")}
        rc["other"]["coupling_ff"] = 20
        choice = wave_route._select(relays, profile, rc, {"b": 2}, 1, 1)
        self.assertEqual(choice["data_nets"], ["other"])
        self.assertEqual(choice["pulse_pairs"], [["e1", "f1"]])

    def test_rule_audit(self):
        text = """UNITS DISTANCE MICRONS 1000 ;
NONDEFAULTRULES 1 ;
    - wave_spacing
      + LAYER li1 WIDTH 170 SPACING 170
      + LAYER met1 WIDTH 140 SPACING 280
      + LAYER met2 WIDTH 140 SPACING 420
      + LAYER met3 WIDTH 300 SPACING 600
      + LAYER met4 WIDTH 300 SPACING 900
      + LAYER met5 WIDTH 1600 SPACING 1600
    ;
END NONDEFAULTRULES
NETS 2 ;
    - e0 ( u0 E ) + USE SIGNAL + NONDEFAULTRULE wave_spacing
      + ROUTED met2 ( 15 17 ) ( 15 23 ) ;
    - f0 ( u0 FAST ) + USE SIGNAL
      + ROUTED met1 ( 15 13 ) ( 18 13 ) ;
END NETS
"""
        wave_route._check_rules(text, ["e0"])
        for changed, nets in ((text, ["f0"]), (text, ["e0", "f0"]),
                              (text.replace("SPACING 420", "SPACING 140"), ["e0"]),
                              (text.replace("+ ROUTED", "+ FIXED"), ["e0"])):
            with self.assertRaises(ValueError):
                wave_route._check_rules(changed, nets)
        log = "".join(f"Net: e0 NDR cost in met{i} (float/int): 1.1/{cost}  Edge cost: 2\n"
                      for i, cost in enumerate([2, 2, 2, 2, 1], 1))
        wave_route._check_tracks(log, ["e0"])
        with self.assertRaises(ValueError):
            wave_route._check_tracks(log.replace("1.1/2", "0.8/1"), ["e0"])

    def test_reject_bad_plan(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "mapped.v").write_text("module dot4_sr; endmodule")
            sha = route.digest(folder / "mapped.v")
            design = dict(cells=[dict(name="relay", type="pulse_relay", stage=0)],
                          phases=["phase0"], evaluates=["eval0"], sha256={"mapped.v": sha})
            for bad in (dict(mapped_sha256="stale"), dict(data_nets=-1),
                        dict(pulse_pairs=True), dict(pulse_pairs=0, data_nets=0),
                        dict(relay_weights={"wrong": 5}), dict(relay_weights={"relay": 0}),
                        dict(extra=True)):
                route.write_json(folder / "wave_route.json", {"mapped_sha256": sha, **bad})
                with self.assertRaises(ValueError):
                    wave_route.prepare(folder, design)

    def test_saved_route_paths(self):
        liberty = Path(os.getenv("SKY130HD", route.OPENROAD / "test/sky130hd")) / TT
        if not liberty.is_file() or not shutil.which("sta"):
            self.skipTest("Requires the SKY130 HD TT library and OpenSTA")
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with tarfile.open(Path(__file__).with_name("evidence") / "lean2.tar.xz") as archive:
                archive.extractall(folder, filter="data")
            ref = folder / "route"
            for name in ("mapped.v", "design.json", "fast.lef", "fast.lib", "pulse_relay.spice"):
                shutil.copyfile(ref / name, folder / name)
            shutil.copyfile(Path(wave_route.__file__).with_suffix(".tcl"), folder / "wave_route.tcl")
            design = json.loads((folder / "design.json").read_text())
            plan = dict(mapped_sha256=route.digest(folder / "mapped.v"), reference=str(ref))
            route.write_json(folder / "wave_route.json", plan)
            wave_route.prepare(folder, design)
            report = json.loads((folder / "wave_route_profile.json").read_text())
            self.assertEqual(len(report["before"]), sum(b["relays"] for b in design["banks"]))
            selection = report["selection"]
            self.assertEqual(len(selection["pulse_pairs"]), 2)
            self.assertEqual(len(selection["data_nets"]), 8)
            self.assertFalse(set(selection["data_nets"]) & set(selection["protected_hold_nets"]))
            self.assertEqual(set(report["reference_rc"]), set(wave_route._selected(selection)))
            for cell in design["cells"]:
                if cell["type"] == "pulse_relay":
                    row = report["before"][cell["name"]]
                    self.assertEqual(row["setup_path"][-1], cell["pins"]["D"])
                    self.assertEqual(row["hold_path"][-1], cell["pins"]["D"])
            (ref / "design.spef").write_text("stale")
            with self.assertRaisesRegex(ValueError, "Changed reference input"):
                wave_route.prepare(folder, design)


if __name__ == "__main__":
    unittest.main()
