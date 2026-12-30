"""Check generated control devices, physical views, footprint and short pulse traces."""

from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from squeeze import HERE, MASTERS, draw, synthesize
from verify import digest, generate, access, directions, macro
from inherited import merge, NARROW
from pulse import BITS, LIBS, PERIOD
from surfing.layout.deck import shared
import test_generate
import test_route

SURF = HERE.parent


def load(path):
    return json.loads(path.read_text())


class ControlTest(unittest.TestCase):
    def test_area(self):
        inventory = load(SURF / "area/folded_def.json")["cut2_folded"]
        controls = load(HERE / "controls.json")
        baseline = load(NARROW.with_suffix(".json"))
        self.assertEqual(baseline["schematic_sha256"], controls["schematic_sha256"])
        self.assertEqual(set(controls["cells"]), set(MASTERS))
        area = [Decimal(0), Decimal(0)]
        for name in MASTERS:
            old, new = baseline["cells"][name], controls["cells"][name]
            self.assertEqual(old["logical_fets"], new["logical_fets"])
            self.assertEqual(old["ports"], new["ports"])
            self.assertEqual(old["directions"], new["directions"])
            self.assertLess(new["area_um2"], old["area_um2"])
            for i, row in enumerate((old, new)):
                area[i] += Decimal(str(row["area_um2"])) * inventory["counts"][name]
        self.assertEqual(area[0] - area[1], Decimal("1891.8144"))
        self.assertEqual(
            Decimal(str(inventory["occupied_um2"])) - area[0] + area[1], Decimal("42020.3008")
        )

    def test_views(self):
        controls = load(HERE / "controls.json")
        self.assertEqual(controls["abutment"]["instances"], 4 * len(MASTERS))
        self.assertEqual(controls["abutment"]["items"], 0)
        for filename, expected in controls["sha256"].items():
            self.assertEqual(digest(HERE / filename), expected)
        source = generate.example("narrow")[0]
        self.assertEqual(controls["schematic_sha256"], sha256(source.encode()).hexdigest())
        views = []
        deck = test_generate.read((HERE / "controls.spice").read_text())
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "source.spice"
            path.write_text(source)
            for name in MASTERS:
                with self.subTest(name=name):
                    pair, cell, stats = synthesize(path, name)
                    row = controls["cells"][name]
                    self.assertEqual(stats, row["route"])
                    self.assertEqual(cell.width / 1000, row["width_um"])
                    self.assertEqual({k: list(v) for k, v in cell.pins.items()}, row["pin_centres_nm"])
                    self.assertEqual(sha256(cell.script().encode()).hexdigest(), row["tcl_sha256"])
                    self.assertEqual(row["access_drc_errors"] + row["drc_errors"], 0)
                    self.assertTrue(row["gds_roundtrip_match"] and row["mos_graph_match"])
                    test_generate.CompilerTest().check_netlist(pair, deck[name], row)
                    _, terminals, signals = draw(pair, cell.width, name not in ("surf_tx2", "surf_rx"))
                    test_route.RoutingTests().check_metal(cell, terminals, signals, stats)
                    self.assertEqual(sum(r[0] == "v2" for r in access(cell).rects), len(signals))
                    views.append(macro(cell, directions(pair)))
        self.assertEqual(
            (HERE / "controls.lef").read_text(), "VERSION 5.8 ;\n" + "".join(views) + "END LIBRARY\n"
        )

    def test_variants(self):
        original, none = merge("original")
        self.assertEqual(NARROW.read_text(), original)
        self.assertFalse(none)
        combined, all_names = merge("all")
        io, io_names = merge("io")
        timing, timing_names = merge("timing")
        self.assertEqual(all_names, set(MASTERS))
        self.assertFalse(io_names & timing_names)
        self.assertEqual(io_names | timing_names, all_names)
        for name in all_names:
            selected, unselected = (io, timing) if name in io_names else (timing, io)
            self.assertEqual(test_generate.read(selected)[name], test_generate.read(combined)[name])
            self.assertEqual(test_generate.read(unselected)[name], test_generate.read(original)[name])

    def test_inherited_wires(self):
        deck, _ = merge("all")
        cell_model = sha256(shared(deck).encode()).hexdigest()
        for name, source in (("standard", "tt"), ("carry", "carry")):
            trial = load(HERE / f"evidence/{name}.json")
            control = load(SURF / f"folded_rc/evidence/routed_{source}680.json")
            self.assertEqual(trial["includes_sha256"]["substitution.spice"], cell_model)
            for key in ("source", "data_offset_ps", "step_ps", "coverage", "fixed_read_ps", "stress"):
                self.assertEqual(trial[key], control[key])
            for key in ("spef_sha256", "graph_sha256", "connected_pins", "coupling_caps"):
                self.assertEqual(trial["annotation"][key], control["annotation"][key])
            self.assertTrue(trial["annotation"]["preview"])
            self.assertEqual(sum(trial["annotation"]["substituted_counts"].values()), 145)
            self.assertEqual(trial["annotation"]["controls_spice_sha256"], digest(LIBS["controls"]))
            self.assertEqual(trial["annotation"]["narrow_spice_sha256"], digest(NARROW))
            self.assertTrue(trial["annotation"]["source_route_warnings"])
            self.assertEqual([row["delay_ps"] for row in trial["fixed_trials"]], [1940, 1960, 1980])
            self.assertTrue(all(row["bad_bits"] == 0 for row in trial["fixed_trials"]))
            self.assertEqual(trial["errors"], {})
            self.assertEqual(trial["verdict"], "pass")

    def test_joint_wires(self):
        for burst in ("standard", "carry"):
            controls = load(HERE / f"evidence/{burst}.json")
            trimmed = load(SURF / f"relay_trim/evidence/relay_and_{burst}_680.json")
            joint = load(HERE / f"evidence/joint_{burst}.json")
            for trial in (controls, joint):
                other = trial["cross_extractor"]
                self.assertEqual(other["read_ps"], 2000)
                self.assertEqual([x["delay_ps"] for x in other["trials"]], [1980, 2000, 2020])
                self.assertTrue(other["guarded"])
                self.assertTrue(all(row["bad_bits"] == 0 for row in other["trials"]))
                self.assertTrue(any(a <= 1980 and b >= 2020 for a, b in trial["common_q_bands_ps"]))
                self.assertEqual(trial["annotation"]["control_savings_um2"], 472.9536)
            self.assertEqual(controls["annotation"]["projected_cell_area_um2"], 10505.0752)
            self.assertEqual(joint["annotation"]["projected_cell_area_um2"], 10009.6)
            self.assertEqual(joint["annotation"]["substitution"], trimmed["annotation"]["substitution"])
            self.assertEqual(joint["includes_sha256"], {
                **controls["includes_sha256"], "alt.spice": trimmed["includes_sha256"]["alt.spice"]
            })
            for source in (controls, trimmed):
                for key in ("source", "data_offset_ps", "step_ps", "coverage", "fixed_read_ps"):
                    self.assertEqual(joint[key], source[key])
                for key in ("spef_sha256", "graph_sha256", "connected_pins", "coupling_caps"):
                    self.assertEqual(joint["annotation"][key], source["annotation"][key])
            self.assertEqual(joint["errors"], {})
            self.assertEqual(joint["verdict"], "pass")
            self.assertTrue(joint["cross_extractor"]["guarded"])

    def test_pulse(self):
        report = load(HERE / "pulse.json")
        self.assertEqual(report["bits"], BITS)
        self.assertEqual(report["period_ps"], PERIOD)
        self.assertEqual(report["models_sha256"], digest(SURF / "models.sha256"))
        self.assertEqual(report["spice_sha256"], {name: digest(path) for name, path in LIBS.items()})
        for corner in PERIOD:
            results = report[corner]
            self.assertEqual(set(results), set(LIBS))
            for variant in results.values():
                for lane in ("a", "b"):
                    self.assertEqual(variant[lane]["bits"], BITS)
                    self.assertGreater(variant[lane]["tx_width_ps"][0], 0)
            latest = lambda variant: max(
                results[variant][lane]["root_to_settled_q_ps"][1] for lane in ("a", "b")
            )
            self.assertLess(latest("controls"), latest("narrow"))


if __name__ == "__main__":
    unittest.main()
