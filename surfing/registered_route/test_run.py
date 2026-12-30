"""Offline checks for HD connectivity and mixed-height strip power."""

from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from surfing.registered_route import audit, run
from surfing.wires import report


class Registered(unittest.TestCase):
    def test_boundary_and_clocks(self):
        for tile in (False, True):
            devices, lines = run.boundary(tile)
            counts = Counter(k for k, _ in devices.values())
            n = 64 if tile else 32
            m = 40 if tile else 10
            self.assertEqual(len(lines), 324 if tile else 131)
            self.assertEqual(counts["dlxtn_1"], n)
            self.assertEqual(counts["dfxtp_1"], m)
            self.assertEqual(counts["bufinv_16"], n)
            drivers = set()
            for kind, pins in devices.values():
                out = pins[run.PINS[kind][-1]]
                self.assertNotIn(out, drivers)
                drivers.add(out)
                self.assertTrue(report.group(out))
            for i in range(n):
                arm = (i % 16)//4 if i < 32 else i//8
                self.assertEqual(devices[f"xl{i}"][1]["GATE_N"], f"lc{arm}")
                self.assertEqual(devices[f"xboost{i}"][1]["Y"], f"d{i}")
                self.assertEqual(devices[f"xl{i}"][1]["D"], f"neg{i}" if tile else f"ext{i}")
            for i in range(m):
                self.assertEqual(devices[f"xout{i}"][1]["D"], f"q{i}")

    def test_floorplan(self):
        self.assertIn("177.760 204.960", run.floorplan(6, 4))
        self.assertIn("351.840 368.160", run.floorplan(4, 4, 6))
        self.assertIn("154.000 181.200", run.floorplan(6, 4, profile="folded"))
        self.assertIn("286.000 324.080", run.floorplan(4, 4, 6, profile="folded"))
        for strips in ((3, 4), (6, 0), (6, 4, 1)):
            self.assertRaises(ValueError, run.floorplan, *strips)

    def test_split_preserves_every_other_connection(self):
        base, _ = run.boundary(tile=True)
        split, lines = run.boundary(tile=True, split=True)
        self.assertEqual(len(lines), 328)
        self.assertEqual(len(split), 328)
        for k in range(4):
            root = f"k{k}_caproot3"
            self.assertEqual(split.pop("x"+root), ["clkbuf_4", {"A": "clk", "X": root}])
            arm = split[f"xk{k}_cap0_1b"][1]
            self.assertEqual(arm["A"], root)
            arm["A"] = f"k{k}_caproot0"
        self.assertEqual(split, base)

    def test_extra_loads_have_no_output_sinks(self):
        base, _ = run.boundary(tile=True, split=True)
        loaded, _ = run.boundary(tile=True, split=True, spares=True)
        self.assertEqual(len(loaded), 352)
        self.assertEqual(loaded, base | run.capture_loads())
        sinks = Counter(pins["CLK"] for kind, pins in loaded.values() if kind == "dfxtp_1")
        for kind, pins in run.capture_loads().values():
            self.assertEqual(kind, "clkinv_2")
            self.assertIn(sinks.pop(pins["A"]), [1, 2])
            self.assertFalse(any(value == pins["Y"] for k, m in loaded.values()
                                 for pin, value in m.items() if pin != run.PINS[k][-1]))
        self.assertFalse(sinks)
        self.assertRaises(ValueError, run.boundary, True, False, True)

    def test_unloaded_leaf_driver_has_no_wire_record(self):
        def write_fixture(path, net):
            graph = dict(spares=True, ports=["clk"],
                         cells={"xk0_load0": ["clkinv_2", {"A": "clk", "Y": net}]},
                         physical_kinds={"xk0_load0": run.HD+"clkinv_2"},
                         nets={"clk": {"clk": "output", "xk0_load0:A": "input"},
                               net: {"xk0_load0:Y": "output"}})
            for filename, data in [("graph.json", graph), ("sink_r.json", {"xk0_load0:A": 2}),
                                   ("rc.json", {"clk": dict(max_res_ohm=2, cap_ff=1, coupling_ff=0)})]:
                (path/filename).write_text(json.dumps(data))
            (path/"routed.spef").touch()
            names = ("graph.json", "sink_r.json", "rc.json", "routed.spef")
            digests = {name: report.digest(path/name) for name in names}
            (path/"results.json").write_text(json.dumps({"sha256": digests}))
        with TemporaryDirectory() as tmp:
            p = Path(tmp)
            write_fixture(p, "k0_spare0")
            self.assertEqual(set(audit.pins(p)["nets"]), {"clk"})
            write_fixture(p, "k1_spare0")
            self.assertRaises(ValueError, audit.pins, p)

    def test_supply_feed_endpoints(self):
        def stripes(net, x, y):
            return (f"- {net} + USE POWER\n"
                    f" NEW met4 3200 + SHAPE STRIPE ( {x} 0 ) ( {x} 50000 )\n"
                    f" NEW met5 3200 + SHAPE STRIPE ( 0 {y} ) ( 60000 {y} )\n"
                    f" NEW met4 0 + SHAPE STRIPE ( {x} {y} ) via5_6_3200_3200_2_2_test ;\n")
        text = ("DIEAREA ( 0 0 ) ( 60000 50000 ) ;\nSPECIALNETS 2 ;\n"
                + stripes("VSS", 3000, 4000) + stripes("VDD", 8000, 9000)
                + "END SPECIALNETS\n")
        self.assertEqual(audit.edge_supplies(text)["VDD"]["via4_cuts"], 4)
        for old, new in [("3000 50000", "3000 49995"), ("60000 9000", "50000 9000"),
                         ("2_2_", "1_2_"), ("8000 9000", "8000 9500")]:
            with self.subTest(before=old), self.assertRaises(ValueError):
                audit.edge_supplies(text.replace(old, new))

    def test_guides(self):
        self.assertEqual(run.route_tcl(True).replace("source guides.tcl\n", ""), run.route_tcl())
        self.assertIn("met1-met5", run.route_tcl())
        self.assertIn("-drc_report_iter_step 1", run.route_tcl())
        self.assertEqual(run.route_tcl(edge_grid=True).count("3.200 -extend_to_boundary"), 2)
        self.assertNotIn("-extend_to_boundary", run.route_tcl())

    def test_rails(self):
        def body(net, pin, hd, y, x):
            vias = "\n".join(f" NEW met{i} 0 + SHAPE STRIPE ( {x} {y} ) via{i}" for i in (1,2,3))
            return (f"- {net} ( * {pin} ) ( * {hd} ) + USE POWER\n"
                    f" NEW met4 1600 + SHAPE STRIPE ( {x} 760 ) ( {x} 3960 )\n"
                    f" NEW met1 480 + SHAPE FOLLOWPIN ( {min(1000, x-800)} {y} ) "
                    f"( {max(10200, x+800)} {y} )\n{vias} ;\n")
        text = ("DIEAREA ( 0 0 ) ( 12000 5000 ) ;\n"
                "ROW R unithd 1000 1000 N DO 20 BY 1 STEP 460 0 ;\n"
                "- via1 + VIARULE M1M2_PR + CUTSIZE 150 150 + LAYERS met1 via met2 "
                "+ CUTSPACING 170 170 + ENCLOSURE 85 165 55 85 + ROWCOL 1 5 ;\nSPECIALNETS 2 ;\n"
                + body("VSS", "vss", "VGND", 1000, 10000) + body("VDD", "vdd", "VPWR", 3720, 1200)
                + "END SPECIALNETS\n")
        rails = audit.supplies(text)
        self.assertEqual(rails["VDD"]["stacks"], 1)
        self.assertEqual(rails["VDD"]["extensions"][0]["left_nm"], 600)
        self.assertEqual(rails["VSS"]["extensions"][0]["right_nm"], 600)
        for a, b in [
            (" N DO", " FS DO"), ("met2 0", "met1 0"), ("VPWR","VDD"),
            ("10800 1000", "10195 1000"),  # Missing end of row.
            ("1000 1000 ) (", "1005 1000 ) ("),  # Missing start.
            ("10800 1000", "10805 1000"),  # Beyond the via landing.
            ("400 3720", "405 3720"),  # Landing is not completely covered.
            ("12000 5000", "10900 5000"),  # Less than one met1 spacing to die.
            ("10000 1000 ) via2", "10005 1000 ) via2"),  # Disconnected stack.
            ("10000 760", "10005 760"),  # Stripe is offset from via.
            ("85 165", "90 165"),  # Array enclosure no longer matches stripe.
            ("1200 760 ) ( 1200 3960", "9900 760 ) ( 9900 3960"),  # Supply short.
        ]:
            with self.subTest(change=a), self.assertRaises(ValueError):
                audit.supplies(text.replace(a, b))

    def test_measurements(self):
        case = json.loads(Path(__file__).with_name("dot4_reg.json").read_text())
        r = case["route"]
        self.assertEqual(sum(r["counts"].values()), 546)
        self.assertEqual(case["layout"]["instances"], 546)
        self.assertEqual(sum(g["cap_ff"]["n"] for g in r["statistics"].values()), r["routed_nets"])
        self.assertAlmostEqual(r["cell_area_um2"],
                               case["boundary_area_um2"]+case["core_cell_area_um2"])
        self.assertEqual(sum(c["rails"] for c in case["rails"].values()), 39)
        self.assertEqual(r["router_violations"], 0)
        self.assertEqual(len(case["interface"]["nets"]), 175)

    def test_tile_measurements(self):
        case = json.loads(Path(__file__).with_name("tile_reg.json").read_text())
        route = case["route"]
        self.assertEqual(sum(route["counts"].values()), 1984)
        self.assertEqual(route["routed_nets"], 3270)
        self.assertEqual(route["sink_pins"], 6656)
        self.assertEqual(route["router_violations"], 0)
        self.assertEqual(len(case["repaired_guides"]), 9)
        self.assertAlmostEqual(case["boundary_area_um2"], 5014.8096)
        self.assertAlmostEqual(route["cell_area_um2"],
                               case["core_cell_area_um2"] + case["boundary_area_um2"])
        self.assertEqual(len(case["interface"]["nets"]), 430)


if __name__ == "__main__":
    unittest.main()
