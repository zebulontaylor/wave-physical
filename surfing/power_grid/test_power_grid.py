"""Replay power evidence without requiring the layout builds or raw traces."""

from importlib.util import find_spec
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.power_grid.connected import local_return
from surfing.power_grid.current import EVIDENCE, integrate, reference, verify
from surfing.power_grid.grid import circuit, mesh, pin_names, solve


def read(path):
    return json.loads(path.read_text())


class Network(unittest.TestCase):
    def test_interpolate(self):
        # i(t) = 2t, with both integration boundaries between samples.
        self.assertAlmostEqual(integrate([0, 2, 5], [0, 4, 10], 1, 4), 15)
        with self.assertRaises(ValueError):
            integrate([0, 1], [0, 1], -1, 1)

    def test_pin_polarity(self):
        lef = """MACRO inv
  PIN vdd
    PORT
      LAYER met1 ;
      RECT 0 5.270 1.840 5.610 ;
    END
  END vdd
END inv"""
        sizes = {"inv": (1840, 5440)}
        self.assertEqual(pin_names(lef, sizes)["inv"]["VDD"], "vdd")
        with self.assertRaises(ValueError):
            pin_names(lef.replace("vdd", "vss"), sizes)

    def test_grid_units_and_cuts(self):
        body = """( * vdd ) + USE POWER
          + ROUTED met5 1600 + SHAPE STRIPE ( 0 3000 ) ( 3200 3000 )
          NEW met4 1600 + SHAPE STRIPE ( 1600 0 ) ( 1600 4000 )
          NEW met1 480 + SHAPE FOLLOWPIN ( 0 1000 ) ( 3200 1000 )
          NEW met1 0 + SHAPE STRIPE ( 1600 1000 ) A
          NEW met2 0 + SHAPE STRIPE ( 1600 1000 ) B
          NEW met3 0 + SHAPE STRIPE ( 1600 1000 ) C
          NEW met4 0 + SHAPE STRIPE ( 1600 3000 ) D"""
        arrays = dict(A=("met1", "met2", "via", 5), B=("met2", "met3", "via2", 4),
                      C=("met3", "met4", "via3", 4), D=("met4", "met5", "via4", 1))
        ref = read(HERE/"results.json")
        edges, ends, _ = circuit(mesh(body, arrays), {}, "VDD", (3200, 4000),
                                 (ref["resistance"], ref["dc_limits"]))
        self.assertEqual(len(ends["met5"]), 2)
        by_layer = {layer: (ohms, limit) for _, _, layer, ohms, limit in edges}
        self.assertAlmostEqual(by_layer["met5"][0], .0285)
        self.assertAlmostEqual(by_layer["met1"][1], 1.344)
        self.assertAlmostEqual(by_layer["via"][0], .9)
        self.assertAlmostEqual(by_layer["via"][1], 1.45)
        with self.assertRaisesRegex(ValueError, "via2"):
            mesh(body.replace("1000 ) B", "2000 ) B"), arrays)
        with self.assertRaisesRegex(ValueError, "via4"):
            mesh(body.split("NEW met4 0")[0], arrays)

    @unittest.skipUnless(find_spec("scipy"), "install SciPy for sparse solves")
    def test_parallel_feeds(self):
        edges = [(0, 1, "a", 3., 10.), (1, 2, "b", 6., 10.)]
        volts, ma = solve(edges, [0, 2], {"x": 1}, {"x": 6.})
        self.assertAlmostEqual(volts["x"], 12)
        self.assertAlmostEqual(ma[0], 4)
        self.assertAlmostEqual(ma[1], 2)
        with self.assertRaisesRegex(ValueError, "disconnected"):
            solve(edges+[(3, 4, "c", 1., 1.)], [0, 3], {"x": 1}, {"x": 1.})

    def test_bulk_and_capacitor(self):
        model = ".subckt a d g vdd\nM0 d g 0 0 nfet nrd=0\nC0 0 d 2f\n.ends\n"
        self.assertEqual(local_return(model),
                         ".subckt a d g vdd pg_return\nM0 d g pg_return pg_return nfet nrd=0\n"
                         "C0 pg_return d 2f\n.ends\n")
        with self.assertRaises(ValueError):
            local_return("Xother a b 0 nested")

    @unittest.skipUnless(find_spec("numpy"), "install NumPy for transient replay")
    def test_waveform_conservation(self):
        from surfing.power_grid.measure import rails
        t = [0., 1., 2.]
        s = {"rise_ps": 0, "period_ps": 2, "words": [0]}
        # The 1 mA load drops 2 mV across the two one-ohm supply resistors.
        trace = {"pg_vdd_x": [1.799]*3, "pg_vss_x": [.001]*3, "i(vdd)": [-.001]*3,
                 "pg_vdd_unused": [1.8]*3}
        loads = {"VDD": {"x": "pg_vdd_x"}, "VSS": {"x": "pg_vss_x"}}
        edges = [("vdd", "pg_vdd_x", "met1", 1, 1.5), ("0", "pg_vss_x", "met1", 1, 1.5),
                 ("vdd", "pg_vdd_unused", "met1", 1, 1.5)]
        result = rails(s, t, trace, loads, edges, 1.8)
        self.assertEqual(result["max_loss"]["mv"], 2)
        self.assertEqual(result["grid_energy_pj"], .000004)
        with self.assertRaisesRegex(ValueError, "imbalance"):
            rails(s, t, dict(trace, **{"i(vdd)": [-.002]*3}), loads, edges, 1.8)


class Archive(unittest.TestCase):
    def test_connected_burst(self):
        ideal = reference("folded680")
        d = read(HERE/"tt680.json")
        layout = read(HERE/"results.json")["layouts"]["dot4_folded"]
        supply = d["annotation"]["supply"]
        self.assertEqual(supply["ideal_deck"], ideal["deck_sha256"])
        self.assertEqual(supply["routed_def"], layout["sha256"]["routed.def"])
        self.assertEqual(supply["cells_lef"], layout["sha256"]["cells.lef"])
        self.assertEqual(supply["resistors"], 1443)
        self.assertEqual({k: v for k, v in d["annotation"].items() if k != "supply"},
                         ideal["annotation"])
        for key in ("coverage", "source", "corner", "supply_v", "temperature_c", "step_ps"):
            self.assertEqual(d[key], ideal[key])
        self.assertEqual(d["verdict"], "pass")
        self.assertFalse(d["errors"])
        self.assertEqual(d["fixed_read_ps"], 1960)
        self.assertEqual(d["alternate_read_ps"], 2000)
        self.assertTrue(d["alternate_guarded"])
        for kind, center in (("fixed", 1960), ("alternate", 2000)):
            trials = d[kind+"_trials"]
            self.assertEqual([t["delay_ps"] for t in trials], [center-20, center, center+20])
            for trial in trials:
                self.assertEqual(trial["bad_bits"], 0)
                self.assertFalse(trial.get("failure"))
                if kind == "fixed":
                    self.assertEqual([int(q["high"], 16) for q in trial["reads"]],
                                     [0, 900, 123, 552, 471, 471])
        for group, count in (("q", 29), ("assist", 1644)):
            row = d["edge_changes"][group]
            self.assertEqual(row["matched"], count)
            self.assertFalse(row["count_mismatch"])
            for bound in ("minimum", "maximum"):
                delta, _, _, _, before, after = row[bound]
                self.assertAlmostEqual(after-before, delta, places=3)

    def test_connected_currents(self):
        d = read(HERE/"tt680.json")["supplies"]
        self.assertLess(d["vdd_feed_error_ma"], 2e-9)
        self.assertLess(d["interior_kcl_error_ma"], 1e-8)
        peak = d["max_loss"]
        self.assertAlmostEqual(peak["vdd_loss_mv"]+peak["vss_rise_mv"], peak["mv"], places=4)
        self.assertEqual(d["branches_over_limit"], {"via": 11, "via4": 4})
        replay = d["fixed_current_replay"]
        self.assertEqual(replay["control"]["max_mean_loss_mv"], max(d["period_max_mean_loss_mv"]))
        for layer, row in d["max_period_ratios"].items():
            self.assertAlmostEqual(row["ma"]/row["limit_ma"], row["ratio"], places=5)
            self.assertEqual(replay["control"]["max_ratio"][layer], row["ratio"])
        self.assertGreater(replay["die_wide5"]["max_ratio"]["via"], 1)
        for variant in ("die_wide4", "die_wide45"):
            self.assertLess(max(replay[variant]["max_ratio"].values()), 1)

    def test_integrals(self):
        currents = read(HERE/"current.json")
        self.assertEqual(set(currents), set(EVIDENCE))
        for name, row in currents.items():
            verify(row, reference(name))
            with self.assertRaises(ValueError):
                verify(dict(row, outside_ma_ps=row["outside_ma_ps"] + 1), reference(name))

    def test_routes(self):
        records = read(HERE/"results.json")["layouts"]
        paths = {"dot4_pack134": "pack_rows", "dot4_padfree": "padfree",
                 "dot4_folded": "compact_route/folded", "cut2_guide": "compact_repairs",
                 "dot4_reg": "registered_route", "tile_reg": "registered_route"}
        currents = read(HERE/"current.json")
        for key, d in records.items():
            expected = d["copies"]*max(currents[d["current_case"]]["period_ma"])
            self.assertEqual(d["current_ma"], round(expected, 6))
            if key in paths:
                route = read(HERE.parent/paths[key]/(key+".json"))
                if key.endswith("_reg"):
                    route = route["route"]
                for file, value in d["sha256"].items():
                    self.assertEqual(route["sha256"][file], value)
            for rail in d["grid"].values():
                stripes = rail["stripes"]
                self.assertEqual(rail["cuts"]["via4"], stripes["met4"]*stripes["met5"])
                self.assertEqual(rail["cuts"]["via"], stripes["met4"]*stripes["met1"]*5)
                for cut in ("via2", "via3"):
                    self.assertEqual(rail["cuts"][cut], stripes["met4"]*stripes["met1"]*4)
            for case in d["cases"].values():
                self.assertEqual(set(case["above"]), {k for k,v in case["max_ratio"].items() if v > 1})
                self.assertLessEqual(case["max_assist_mismatch_mv"], case["loop_mv"][1]-case["loop_mv"][0]+.002)
            if key in ("dot4_folded", "dot4_pack134"):
                self.assertLess(2.49*d["grid"]["VDD"]["cuts"]["via4"], expected)
            self.assertFalse(d["cases"]["die_wide4"]["above"])


if __name__ == "__main__":
    unittest.main()
