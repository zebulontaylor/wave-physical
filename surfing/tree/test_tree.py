"""Check fanout, pulse measurements and the reduced and distributed RC models."""

from collections import Counter
from hashlib import sha256
import json
import math
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.tree import calibrate, inventory, measure, routed
from surfing.tree.tree import distribute


class TestTree(unittest.TestCase):
    def test_all_fanouts(self):
        for tx in (False, True):
            for prune in (False, True):
                for count in range(1, 1+(32 if tx else 64)):
                    with self.subTest(count=count, tx=tx, prune=prune):
                        pins = [f"f{k}" for k in range(count)]
                        fragment, info = distribute("tap", "u", pins, tx=tx, prune=prune)
                        rows = [line.split() for line in fragment.splitlines()]
                        self.assertEqual(len({r[0] for r in rows}), len(rows))
                        receivers = [r[2] for r in rows if r[0].startswith("R")
                                     and r[2] in pins]
                        self.assertEqual(receivers, pins)
                        loads = Counter(r[1] for r in rows if r[0].startswith("R"))
                        self.assertLessEqual(max(loads.values()), 4 if tx else 8)
                        slots = count*(2 if tx else 1)
                        self.assertEqual(info["leaves"], math.ceil(slots/8) if prune else 8)
                        self.assertEqual(info["branches"], math.ceil(slots/32) if prune else 2)
                        self.assertEqual(info["inverters"], sum(r[0].startswith("X") for r in rows))
                        for key, prefix in (("padding_ff", "Cpad"), ("wire_ff", "Cwire")):
                            self.assertAlmostEqual(info[key], sum(float(r[3][:-1]) for r in rows
                                                                 if r[0].startswith(prefix)))

    def test_bad_arguments(self):
        for pins, kwargs in [([], {}), (["A", "a"], {}), (["tap"], {}),
                             (["a", "b"], dict(tx=True, capacity=3)),
                             (["a"], dict(capacity=65)), (["a"], dict(length=(1,))),
                             (["a"], dict(length=-1)), (["a"], dict(pad_ff=float("nan")))]:
            with self.assertRaises(ValueError):
                distribute("tap", "u", pins, **kwargs)

    def test_inventory(self):
        dot, tile = (inventory.report()[name] for name in ("dot4", "tile"))
        for rows, outputs, inv, cap in [(dot, 484, [160, 92], [2216.06364, 505.60012]),
                                        (tile, 2000, [680, 368], [9981.01104, 2090.40048])]:
            for j, kind in enumerate(["padded", "pruned"]):
                self.assertEqual(rows[kind]["outputs"], outputs)
                self.assertEqual(rows[kind]["inverters"], inv[j])
                self.assertAlmostEqual(rows[kind]["padding_ff"], cap[j])
            self.assertLess(rows["pruned"]["area_um2"], rows["padded"]["area_um2"])

    def test_crossings(self):
        r, up, down = measure.pulses([0, 10, 20, 30], [0, 1, 1, 0], 1, 1, "p")
        self.assertEqual((r["rise_ps"], r["fall_ps"], up, down), ([5], [25], [6], [6]))
        for samples in [[0, .85, 0], [1, 0, 1], [0, 1, 0, 1, 0], [0, 0], [0, 1, .6]]:
            with self.assertRaises(ValueError):
                measure.pulses(range(len(samples)), samples, 1, 1, "p")

    def test_stage_shift(self):
        commands, shifts = measure.perturb(25)
        self.assertEqual(shifts, [-.025, .025]*5 + [.025, -.025]*5)
        self.assertEqual(len(set(commands)), 40)
        self.assertTrue(all(".xh1_" in name for name in commands))

    def test_physical_gains(self):
        lines = ["xb1_0 a b y vdd surf_tap wn=2.4", "xp1_0_l3 a y vdd inv wn=2.4"]
        graph = dict(cells={"xb1_0": ["surf_tap", {"y": "b1_0"}],
                            "xp1_0_l3": ["tree_inv", {"out": "p1_0_l3"}]},
                     boost={"b1_0": 3, "p1_0_l3": 2},
                     physical_kinds={"xb1_0": "surf_tap_3x", "xp1_0_l3": "tree_inv_2x"})
        added = routed.physical_drivers(lines, graph)
        self.assertEqual(added["copies"], 3)
        self.assertEqual(lines[2:], ["xcopy1_"+lines[0], "xcopy2_"+lines[0], "xcopy1_"+lines[1]])
        layout = routed.extracted_cells(lines, added["gains"])
        self.assertEqual(layout, ["xb1_0 a b y vdd surf_tap_240_3x",
                                  "xp1_0_l3 a y vdd inv_240_2x"])
        libraries = routed.libraries(True)
        for line in layout:
            self.assertIn(".subckt "+line.split()[-1]+" ", libraries["boost.spice"])
        graph["boost"]["b1_0"] = 2
        with self.assertRaises(ValueError):
            routed.physical_drivers(lines, graph)

    def test_ladder_copies(self):
        lines = [row.lower() for row in measure.spine(17, prefix="b0_", short=True).splitlines()
                 if row.startswith("X")]
        count = len(lines)
        self.assertEqual(routed.double_spine(lines)["copies"], 34)
        names = {row.split()[0] for row in lines[count:]}
        self.assertIn("xparallel_xb0_neg2", names)
        self.assertIn("xparallel_xb0_clk3", names)
        self.assertNotIn("xparallel_xb0_clk2", names)
        self.assertNotIn("xparallel_xb0_end0", names)

    def test_ladder_split(self):
        for w, code in ((.95, "095"), (.8, "080")):
            lines = [row.lower() for k in range(4) for row in
                     measure.spine(17, prefix=f"b{k}_", short=True, wn=w).splitlines()
                     if row.startswith("X")]
            routed.double_spine(lines)
            offsets = routed.ladder_split(lines)
            self.assertEqual(len(offsets), 576)
            self.assertEqual(offsets["@m.xparallel_xb1_clk5.xn.mfet[delvto]"], .025)
            self.assertEqual(offsets["@m.xparallel_xb2_clk5.xp.mfet[delvto]"], .025)
            layout = routed.ladder_split(routed.extracted_cells(lines, {}))
            self.assertEqual(len(layout), len(offsets))
            subckt = routed.libraries(True)["support.spice"].split(".subckt inv_"+code)[1]
            for line in subckt.split(".ends")[0].splitlines():
                if line.startswith("M"):
                    name = line.split()[0].lower()
                    shift = layout[f"@m.xb3_neg5.{name}[delvto]"]
                    self.assertEqual(shift, -.025 if "nfet" in line else .025)

    def test_pin_compatible_drive(self):
        base = [row.lower() for row in measure.spine(17, prefix="b2_", short=True,
                                                    wn=.95).splitlines() if row.startswith("X")]
        physical = routed.extracted_cells(base, {})
        plan = routed.size_ladder(base, True, True)
        self.assertEqual(routed.size_ladder(physical, True, True), plan)
        self.assertEqual(plan["changed"], 38)
        self.assertEqual(plan["area_um2"], 0)
        self.assertIn("xb2_clk2 b2_neg1 b2_clk2 vdd inv_080", physical)
        self.assertIn("xb2_neg2 b2_clk2 b2_neg2 vdd inv_130", physical)
        self.assertIn("xb2_neg2 b2_clk2 b2_neg2 vdd inv wn=1.3", base)
        self.assertIn("xb2_end2 b2_clk17 b2_unused2 vdd inv_070", physical)
        layout = routed.ladder_split(physical)
        drive = routed.libraries(True, True)["drive.spice"]
        self.assertIn(".subckt inv_130 ", drive)
        for line in drive.splitlines():
            if line.startswith("M"):
                name = line.split()[0].lower()
                shift = layout[f"@m.xb2_neg2.{name}[delvto]"]
                self.assertEqual(shift, -.025 if "nfet" in line else .025)

    def test_ladder_profile(self):
        profile = routed.SIZES
        rows = [f"xb3_neg{j} a b vdd inv_095" for j in range(len(profile)+1)]
        plan = routed.size_ladder(rows, False, False, profile=profile)
        self.assertEqual(plan["widths_nm"], [10*n for n in profile])
        self.assertEqual(rows[-1].split()[-1], rows[-2].split()[-1])
        offsets = routed.ladder_split(rows)
        models = "\n".join(routed.libraries(True, profile=profile).values())
        for j, row in enumerate(rows):
            name = row.split()[-1]
            subckt = models.split(".subckt "+name+" ")[1].split(".ends")[0]
            for line in subckt.splitlines():
                if line.startswith("M"):
                    device = line.split()[0].lower()
                    shift = offsets[f"@m.xb3_neg{j}.{device}[delvto]"]
                    self.assertEqual(shift, -.025 if "nfet" in line else .025)

    def test_stretch(self):
        rows = [row.lower() for row in measure.spine(17, prefix="b0_", short=True).splitlines()
                if row.startswith("X")]
        tx = next(row for row in rows if row.startswith("xb0_0 "))
        added = routed.stretch_pulses(rows)
        self.assertEqual(added["inverters"], 32)
        self.assertIn(tx, rows)
        self.assertIn("xb0_1 b0_clk1 xb0_1_end b0_1 vdd surf_tap wn=2.4", rows)
        self.assertIn("xdelay1_xb0_1 b0_neg3 xb0_1_mid vdd inv wn=0.7", rows)
        self.assertIn("xdelay2_xb0_1 xb0_1_mid xb0_1_end vdd inv wn=0.7", rows)
        gain = {"b0_1": 2}
        routed.repeat_drivers(rows, gain)
        self.assertIn("xcopy1_xb0_1 b0_clk1 xb0_1_end b0_1 vdd surf_tap wn=2.4", rows)
        self.assertIn("xb0_1 b0_clk1 xb0_1_end b0_1 vdd surf_tap_240_2x",
                      routed.extracted_cells(rows, gain))
        txonly = [tx, "xb0_1 b0_clk1 b0_neg3 b0_1 vdd surf_tap wn=2.4"]
        self.assertEqual(routed.stretch_pulses(txonly, tx=True)["inverters"], 2)
        self.assertIn("xb0_0_end", txonly[0])
        self.assertNotIn("xb0_1_end", txonly[1])

    def test_routed_extension(self):
        rows = [row.lower().split() for row in measure.spine(17, prefix="b0_", short=True).splitlines()
                if row.startswith("X")]
        ladder = {name: args for name, *args in rows}
        routed.routed_delays(ladder, ["xb0_0", "xb0_4"])
        self.assertEqual(ladder["xdelay1_xb0_0"], ["b0_neg1", "xb0_0_mid", "vdd", "inv", "wn=0.7"])
        self.assertEqual(ladder["xdelay1_xb0_4"][:2], ["b0_neg6", "xb0_4_mid"])
        self.assertEqual(ladder["xdelay2_xb0_4"][:2], ["xb0_4_mid", "xb0_4_end"])
        self.assertEqual(ladder["xb0_4"][:2], ["b0_clk4", "xb0_4_end"])
        self.assertEqual(ladder["xb0_5"][:2], ["b0_clk5", "b0_neg7"])
        self.assertTrue(routed.clock_net("xb0_4_mid"))
        with self.assertRaises(ValueError):
            routed.routed_delays(ladder, ["xb0_0", "xb0_0"])
        with self.assertRaises(ValueError):
            routed.routed_delays(ladder, ["xb0_17"])

    def test_shared_launch(self):
        graph = dict(branches={"f4": ["pa", "xtx1:launch"], "f256": ["pb", "xg256:fast"]},
                     cells={"xtx1": ["surf_tx4", {"launch": "pa", "t0": "t4", "t3": "t7"}],
                            "xg256": ["sbuf", {"fast": "pb", "at": "t7", "yt": "t256"}]})
        self.assertEqual(list(routed.data_edges(graph)), [("f4", "f256")])

    def test_recovery(self):
        volts = {"a": [0, 1.8, 0, 0, 1.8, 0], "b": [0, 1.8, .2, .2, 1.8, 0]}
        result = routed.recovery(range(0, 60, 10), volts, {"f0": "a", "f1": "b"})
        self.assertEqual(result["min_low_ps"], (12, "f0"))
        self.assertEqual(result["bad_low"], ["f1"])

    def test_spef(self):
        # Both sections describe the same coupling. Only one capacitor
        # should remain. The coupling to the omitted data net goes to ground.
        nets = {"clk": {"clk": "output", "x:in": "input"},
                "b0_1": {"x:out": "output", "y:in": "input"}}
        spef = """*C_UNIT 1 PF
*R_UNIT 1 OHM
*DELIMITER :
*DESIGN_FLOW "PIN_CAP NONE"
*NAME_MAP
*1 x
*2 y
*3 b0_1
*D_NET clk .003
*CONN
*P clk I
*I *1:in I
*CAP
1 clk .001
2 *1:in *1:out .002
*RES
1 clk *1:in 10
*END
*D_NET *3 .005
*CONN
*I *1:out O
*I *2:in I
*CAP
1 *1:in *1:out .002
2 data *2:in .003
*RES
1 *1:out *2:in 20
*END
"""
        lines, stats = routed.wiring(spef, nets)
        self.assertEqual(stats, dict(nets=2, internal_coupling_caps=1,
                                     resistors=2, grounded_cap_ff=4))
        self.assertEqual(len(lines), 5)
        with self.assertRaises(ValueError):
            routed.wiring(spef.replace("1 *1:in *1:out", "1 data *1:out"), nets)
        with self.assertRaises(ValueError):
            routed.wiring(spef.replace("OHM", "KOHM"), nets)


class TestMeasurements(unittest.TestCase):
    def test_process_and_load(self):
        saved = json.loads((HERE/"results.json").read_text())
        self.assertEqual(saved["source_sha256"], measure.hashes())
        self.assertEqual(saved["words"], list(measure.WORDS))
        self.assertEqual(set(saved["cases"]), set(measure.CORNERS))
        for corner, rows in saved["cases"].items():
            self.assertEqual(set(rows), set(measure.CASES))
            for case, row in rows.items():
                _, meta, _ = measure.deck(corner, case)
                self.assertEqual(json.loads(json.dumps(meta)), {k: row[k] for k in meta})
                for bank, count in zip(row["banks"], measure.WIDTHS, strict=True):
                    self.assertEqual(bank["events"], count*len(saved["words"]))
                    self.assertGreaterEqual(bank["min_peak_v"], .9*row["supply_v"])
                    self.assertLess(bank["width_ps"][1], row["period_ps"])
                    if bank["input_overlap_ps"] is not None:
                        self.assertGreater(bank["input_overlap_ps"][0], 0)
                    for field in ("insertion_ps", "branch_ps", "leaf_ps", "width_ps",
                                  "data_width_ps", "rise_20_80_ps", "fall_80_20_ps"):
                        a, b = bank[field]
                        self.assertTrue(0 < a <= b < row["period_ps"])
            skew = {name: max(row["banks"][1]["skew_ps"]) for name, row in rows.items()}
            for case in ("wires", "threshold"):
                self.assertGreater(skew[case], skew["nominal"])
            self.assertLess(rows["pruned"]["counts"][2]["padding_ff"],
                            rows["nominal"]["counts"][2]["padding_ff"])

    def test_active_pin_calibration(self):
        saved = json.loads((HERE/"calibration.json").read_text())
        for geometry, cases in calibrate.CASES.items():
            for case in cases:
                trial = saved[geometry][case]
                source, files, _, loads = calibrate.trial(geometry, case)
                for name, text in {"run.sp": source, **files}.items():
                    self.assertEqual(trial["sha256"][name], sha256(text.encode()).hexdigest())
                self.assertEqual(trial["loads_ff"], loads)
                for gate, count in zip(calibrate.GATES, measure.WIDTHS, strict=True):
                    stats = trial["banks"][gate]
                    self.assertEqual(stats["pulses"], 3*count)
                    self.assertGreater(stats["min_peak_v"], 1.62)
        for kind in calibrate.GATES:
            def delay(geometry, case):
                return saved[geometry][case]["banks"][kind]["insertion_ps"]
            self.assertLess(abs(delay("schematic", "active")-delay("schematic", "fixed")), 3)
            active = delay("layout", "active")
            error = abs(active-delay("layout", "metal"))
            self.assertLess(error, abs(active-delay("layout", "fixed")))
            self.assertLess(error, 8)

    def test_routed(self):
        graph = json.loads((HERE.parents[2]/"wave-array/surfing/results.json").read_text())
        sizes = [64, *graph["graphs"]["tile"]["levels"]]
        for route in ("grouped", "spines", "spines_boost", "spines_boost65", "spines_boost65_layout",
                      "spines_boost65_double", "spines_boost65_layout_double",
                      "spines_boost65_double_stretch", "spines_boost65_layout_double_stretch",
                      "spines_boost64_double_stretch", "spines_boost64_layout_double_stretch",
                      "spines_boost64_double_stretch_split", "local_spines", "local_spines_layout",
                      "local", "local_spines_boost_taper", "local_spines_boost_taper70_drive",
                      "local_spines_boost_taper_drive", "local_spines_boost_drive_stretch_tx",
                      "full_raised_layout_metal", "full_raised_layout_taper70_metal",
                      "full_raised_layout_taper_drive_stretch_tx_metal",
                      "full_raised_layout_taper70p6_drive_metal",
                      "full_raised_layout_profile70-70-70-70-95-95-115_metal",
                      "full_raised_layout_profile70-70-70-70-95-95-115_split_metal"):
            data = json.loads((HERE/f"{route}.json").read_text())
            base = route.partition("_boost")[0].partition("_layout")[0]
            geometry = json.loads((HERE.parent/"wires"/f"{base}.json").read_text())
            for source in ("graph.json", "routed.spef"):
                self.assertEqual(data["sha256"][source], geometry["sha256"][source])
            device_sizes = data["route_stats"].get("sizing", {}).get("widths_nm", [])
            profile = [n//10 for n in device_sizes]
            for name, body in routed.libraries("_layout" in route, "_drive" in route, profile).items():
                self.assertEqual(data["sha256"][name], sha256(body.encode()).hexdigest())
            if route.endswith("_metal"):
                self.assertEqual(data["route_stats"]["pin_metal"], routed.metal_loads(geometry["counts"]))
            if geometry.get("boost"):
                self.assertEqual(data["route_stats"]["physical_boost"]["gains"], geometry["boost"])
                self.assertNotIn("boost", data["route_stats"])
            self.assertEqual(data["roots_ps"], routed.ROOTS)
            self.assertEqual(data["route"], route)
            self.assertEqual(set(data["edges"]), {f"f{i}" for i in range(2000)})
            self.assertEqual(len(data["taps"]), 68)
            for kind, bad in (("edges", "bad_pins"), ("taps", "bad_taps")):
                failures = [p for p, r in data[kind].items() if not routed.valid(r)]
                self.assertEqual(failures, data[bad])
            self.assertEqual(sum(row["bad"] for row in data["levels"]), len(data["bad_pins"]))
            extensions = geometry.get("stretch_taps", [])
            self.assertEqual(data["route_stats"]["nets"], 897 + 2*len(extensions))
            if extensions:
                record = data["route_stats"]["physical_stretch"]
                self.assertEqual(record["inverters"], 2*len(extensions))
                self.assertEqual(record["taps"], extensions)
                self.assertNotIn("stretch", data["route_stats"])
                self.assertNotIn("stretch_tx", data["route_stats"])
            self.assertGreater(data["route_stats"]["internal_coupling_caps"], 0)
            self.assertGreater(data["route_stats"]["resistors"], 4000)
            offset = 0
            for row, count in zip(data["levels"], sizes, strict=True):
                names = [f"f{j}" for j in range(offset, offset+count)]
                expected = routed.describe(names, data["edges"])
                self.assertEqual(expected, {key: row[key] for key in expected})
                offset += count
                available = [s for s in row["tree_skew_ps"] if s is not None]
                if available:
                    self.assertGreaterEqual(row["max_skew_ps"], max(available))
                else:
                    self.assertIsNone(row["max_skew_ps"])
                    self.assertEqual(row["bad"], row["pins"])

    def test_repaired_taps(self):
        failed, repaired = (json.loads((HERE/name).read_text())
                            for name in ("spines.json", "spines_boost.json"))
        self.assertEqual(len(failed["bad_pins"]), 72)
        self.assertEqual(set(failed["bad_taps"]), {"b2_0", "b3_10"})
        self.assertEqual(sum(not r["rise_ps"] for r in failed["edges"].values()), 32)
        self.assertEqual(repaired["bad_pins"], [])
        self.assertEqual(repaired["bad_taps"], [])
        self.assertEqual(repaired["checked_hops"], 6208)
        self.assertLess(repaired["levels"][-1]["delay_ps"][1], 2*repaired["period_ps"])
        boost = repaired["route_stats"]["boost"]
        self.assertEqual(boost["copies"], 45)
        self.assertEqual(sum(n-1 for n in boost["gains"].values()), boost["copies"])
        light = json.loads((HERE/"spines_boost65.json").read_text())
        self.assertEqual(light["route_stats"]["boost"]["copies"], 23)
        self.assertEqual((light["bad_taps"], light["bad_pins"]), ([], []))
        self.assertLess(light["levels"][-1]["max_skew_ps"], repaired["levels"][-1]["max_skew_ps"])

    def test_fast_spine(self):
        for suffix, pins, taps in [("", 245, 6), ("_layout", 91, 1)]:
            case = json.loads((HERE/f"spines_boost65{suffix}_double.json").read_text())
            self.assertEqual(len(case["bad_pins"]), pins)
            self.assertEqual(len(case["bad_taps"]), taps)
            self.assertEqual(case["route_stats"]["double_spine"]["copies"], 136)
            for signal in (*case["edges"].values(), *case["taps"].values()):
                self.assertEqual(len(signal["rise_ps"]), 2)
        for suffix, negative in [("", 12), ("_layout", 2)]:
            extra = json.loads((HERE/f"spines_boost65{suffix}_double_stretch.json").read_text())
            self.assertEqual(extra["route_stats"]["stretch"]["inverters"], 128)
            self.assertEqual((extra["bad_pins"], extra["bad_taps"]), ([], []))
            self.assertEqual(extra["recovery"]["bad_low"], [])
            self.assertGreater(extra["recovery"]["min_low_ps"][0], 480)
            self.assertEqual(extra["negative_hops"], negative)
            self.assertEqual(extra["checked_hops"], 6208)
        for suffix in ("", "_layout"):
            fixed = json.loads((HERE/f"spines_boost64{suffix}_double_stretch.json").read_text())
            self.assertEqual(fixed["negative_hops"], 0)
            self.assertGreater(fixed["min_hop"][0], 4)
            self.assertEqual(fixed["route_stats"]["boost"]["copies"], 24)
            self.assertEqual(fixed["checked_hops"], 6208)
        split = json.loads((HERE/"spines_boost64_double_stretch_split.json").read_text())
        self.assertEqual(split["route_stats"]["split"]["fets"], 576)
        self.assertEqual(split["bad_pins"], ["f48", "f49", "f50", "f51"])
        self.assertEqual(split["bad_taps"], [])
        self.assertTrue(all(len(v["rise_ps"]) == 2 for v in split["edges"].values()))

    def test_routed_profile_stress(self):
        stem = "full_raised_layout_profile70-70-70-70-95-95-115"
        nominal, split = (json.loads((HERE/(stem+s)).read_text())
                          for s in ("_metal.json", "_split_metal.json"))
        self.assertEqual((nominal["bad_pins"], nominal["bad_taps"]), ([], []))
        self.assertEqual(nominal["route_stats"]["sizing"]["area_um2"], 0)
        self.assertGreater(nominal["levels"][-1]["delay_ps"][0], 2*nominal["period_ps"])
        self.assertEqual(split["route_stats"]["split"]["fets"], 304)
        self.assertEqual(len(split["bad_pins"]), 15)
        self.assertEqual([j for j, row in enumerate(split["levels"]) if row["bad"]], [5, 7])
        self.assertTrue(all(len(row["rise_ps"]) == 2 for row in split["edges"].values()))
        self.assertGreater(split["levels"][-1]["max_skew_ps"], nominal["levels"][-1]["max_skew_ps"])


if __name__ == "__main__":
    unittest.main()
