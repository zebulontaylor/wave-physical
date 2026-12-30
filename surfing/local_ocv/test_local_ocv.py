"""Offline checks for paired device samples and routed pulse measurements."""

from hashlib import sha256
import json
from math import sqrt
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
sys.path.insert(0, str(SURF.parent))

from surfing.local_ocv.models import draws, geometry, vary, verify
from surfing.local_ocv.run import PERIOD, READ
from surfing.local_ocv.slice import HIGH_PS, compare, join


class ModelTests(unittest.TestCase):
    def test_seed_binding(self):
        terms = ["voff", "vth0", "toxe"]
        a = draws(4, "xg153.m0", terms)
        self.assertEqual(draws(4, "xg153.m0", reversed(terms)), a)
        self.assertNotEqual(draws(4, "xg153.m1", terms), a)
        self.assertNotEqual(draws(5, "xg153.m0", terms), a)
        self.assertEqual(draws(0, "xg153.m0", terms), dict.fromkeys(terms, 0.0))

    def test_masters_are_split(self):
        line = ("M0 y a 0 0 sky130_fd_pr__nfet_01v8__model nrd=0 nrs=0 sa=0 sb=0 sd=0 "
                "nf=1 l=0.15 w=0.55 as=0.165 ps=1.7 ad=0.165 pd=1.7")
        shape = geometry(line)
        self.assertEqual(shape, ("n", .15, .55))
        self.assertEqual(geometry(line.replace("nfet_01v8", "pfet_01v8_hvt")), ("h", .15, .55))
        for extra in (" mult=2", " delvto=1"):
            with self.assertRaises(ValueError):
                geometry(line+extra)
        model = ".subckt inv a y\n"+line+"\nC0 y 0 1.27f\n.ends\n"
        d = dict(deck='.include "test.spice"\nVdd vdd 0 1.8\nX0 a b inv\nX1 b c inv\n.control\n.endc\n',
                 annotation={}, cell_files={"test.spice":model})
        table = {shape:("n.143", "nmos vth0=%(vth0)s", {"vth0":(.4, .003356)})}
        sample, expected = vary(d, table, 1)
        text = sample["cell_files"]["local.spice"]
        self.assertEqual(text.count("C0 y 0 1.27f"), 2)
        self.assertIn("X0 a b local_x0", sample["deck"])
        self.assertIn("X1 b c local_x1", sample["deck"])
        for i in range(2):
            self.assertIn(line.replace(line.split()[5], f"oc{i+1}"), text)
            z = draws(1, f"x{i}.m0", ["vth0"])["vth0"]
            self.assertAlmostEqual(expected[f"@oc{i+1}[vth0]"], .4+.003356*z/sqrt(.15*.55))
        self.assertNotEqual(expected["@oc1[vth0]"], expected["@oc2[vth0]"])
        self.assertEqual(sample["annotation"]["devices"], 2)

    def test_readback(self):
        expected = {"@oc1[toxe]":4.1e-9, "@oc1[vth0]":.45}
        log = "@oc1[vth0] = 0.45\n@oc1[toxe] = 4.10e-09\n"
        self.assertEqual(verify(log, expected)["parameters"], 2)
        for bad in (log+log, "", log.replace(".45", ".42"), log.replace("toxe", "voff")):
            with self.assertRaises(ValueError):
                verify(bad, expected)

    def test_threshold_polarity(self):
        cells = [".subckt inv a y vdd"]
        table = {}
        # The fitted NMOS Vth0 can be negative even for an enhancement-mode device.
        for pol, rail, base in (("n", "0", -.42), ("p", "vdd", -.45)):
            cells.append(f"M{pol} y a {rail} {rail} sky130_fd_pr__{pol}fet_01v8__model "
                         "l=.15 w=.55 nf=1 ad=0 as=0 pd=0 ps=0 nrd=0 nrs=0 sa=0 sb=0 sd=0")
            table[pol, .15, .55] = (pol+".1", f"{pol}mos vth0={{{base}+%(vth0)s}}",
                                    {"vth0":(base, .001)})
        d = dict(deck="X0 a b vdd inv\nX1 b c vdd inv\n", annotation={},
                 cell_files={"test.spice":"\n".join([*cells, ".ends", ""])})
        sample, expected = vary(d, table, 0, threshold_mv={"x0":25, "x1":-25})
        for i, value in enumerate((-.395, -.475, -.445, -.425), 1):
            self.assertAlmostEqual(expected[f"@oc{i}[vth0]"], value)
        models = sample["cell_files"]["local.spice"]
        self.assertIn("oc2 pmos vth0={-0.025+-0.45+", models)
        self.assertIn("oc4 pmos vth0={0.025+-0.45+", models)
        for bad in ({"x0":25}, {"x0":25, "x1":-25, "x2":25}):
            with self.assertRaises(ValueError):
                vary(d, table, 0, threshold_mv=bad)

    def test_assist_overlap(self):
        empty = dict(rise_ps=[], fall_ps=[])
        traces = {"f154":dict(rise_ps=[10], fall_ps=[80])}
        for key, a, b in zip("abc", [2, 4, 14], [32, 45, 90], strict=True):
            traces[f"pin_xg154_{key}t"] = dict(rise_ps=[a], fall_ps=[b])
            traces[f"pin_xg154_{key}f"] = empty
        self.assertEqual(join(dict(id=154, args=[1, 2, 3]), traces),
                         dict(latest_input_minus_assist_ps=[4], shared_high_ps=[18]))


class EvidenceTests(unittest.TestCase):
    def test_dot(self):
        control = json.loads((SURF/"folded_rc/evidence/routed_tt680.json").read_text())
        sample = json.loads((HERE/"dot.json").read_text())
        a = sample["annotation"]
        self.assertEqual(a["nominal_deck_sha256"], control["deck_sha256"])
        for key in ("corner", "supply_v", "temperature_c", "source", "step_ps", "coverage",
                    "data_offset_ps", "ramp_ps", "ngspice", "fixed_read_ps"):
            self.assertEqual(sample[key], control[key])
        for key, value in control["annotation"].items():
            self.assertEqual(a[key], value)
        self.assertTrue(a["coupled"])
        self.assertEqual((a["mismatch_seed"], a["root_high_ps"]), (1, PERIOD//2))
        self.assertEqual(a["model_pins_sha256"], sha256((SURF/"models.sha256").read_bytes()).hexdigest())
        self.assertEqual(a["devices"], 4968)
        self.assertEqual(sum(a["bins"].values()), a["devices"])
        self.assertEqual(a["readback"]["parameters"], sum(
            (3 if k.startswith("n.") else 4)*n for k,n in a["bins"].items()))
        self.assertNotEqual(sample["samples_sha256"], control["samples_sha256"])
        self.assertEqual([r["delay_ps"] for r in sample["fixed_trials"]], [READ-20, READ, READ+20])
        self.assertEqual(sample["verdict"], "pass")
        self.assertFalse(sample["errors"])
        self.assertTrue(sample["alternate_guarded"])
        self.assertEqual(sample["alternate_read_ps"], 1950)
        self.assertEqual([trial["bad_bits"] for trial in sample["three_period_trials"]], [0, 0, 2])
        for row in sample["fixed_trials"]:
            self.assertEqual(row["bad_bits"], 0)
            self.assertEqual(len(row["reads"]), 6)
        for row in sample["quality"].values():
            self.assertEqual(row["observed_rises"], row["expected_rises"])
            self.assertEqual(row["incomplete_groups"], 0)
            self.assertGreaterEqual(row["min_peak"]["volts"], 1.62)
            self.assertLess(row["max_reset"]["volts"], .18)
        self.assertEqual(sample["quality"]["timing"]["min_peak"]["pin"], "f153")
        self.assertLess(sample["quality"]["timing"]["min_peak"]["volts"],
                        control["quality"]["timing"]["min_peak"]["volts"])
        self.assertTrue(all(row["tx_lead_ps"] > 0 for row in sample["handoffs"]))

    def test_slice(self):
        data = json.loads((HERE/"slice.json").read_text())
        dot = json.loads((HERE/"dot.json").read_text())
        for k in ("graph_sha256", "spef_sha256", "model_pins_sha256"):
            self.assertEqual(data[k], dot["annotation"][k])
        self.assertEqual(data["source"]["words"], dot["source"]["words"][:3])
        self.assertEqual((data["devices"], data["active_cells"], data["load_cells"]), (745, 30, 41))
        self.assertEqual((data["zero_draw"]["signals"], data["zero_draw"]["samples"]), (79, 640))
        self.assertLessEqual(data["zero_draw"]["max_abs_v"], 9e-8)
        samples = data["samples"]
        self.assertEqual(data["summary"], compare(data["shared"], samples))
        self.assertEqual(len(samples), 14)
        self.assertEqual([(r["seed"], r["high_ps"]) for r in samples if r["errors"]], [(1,340), (6,340)])
        self.assertEqual(data["summary"]["370"]["passes"], 6)
        self.assertEqual(len({r["local_sha256"] for r in samples}), len(samples)//2)
        self.assertEqual(data["fine"]["step_ps"], 2)
        fine = data["fine"]["samples"]
        for base, detail in zip(samples[2:4], fine, strict=True):
            for k in ("local_sha256", "seed", "high_ps", "errors", "readback"):
                self.assertEqual(base[k], detail[k])
            self.assertLess(abs(base["weakest_timing"]["v"]-detail["weakest_timing"]["v"]), .001)
        for row in [*samples, *fine]:
            self.assertEqual(row["readback"]["parameters"], 2538)
            self.assertIn(row["high_ps"], HIGH_PS)
            self.assertEqual(bool(row["errors"]), row["weakest_timing"]["v"] < 1.62)
            self.assertGreaterEqual(row["lowest_peak"]["v"], 1.62)
            self.assertLess(row["highest_trough"]["v"], .18)
            self.assertGreater(min(row["min_setup_ps"], row["min_hold_ps"]), 0)
        with self.assertRaises(ValueError):
            compare(data["shared"], samples[:-1]+[dict(samples[-1], local_sha256="changed")])


if __name__ == "__main__":
    unittest.main()
