"""Recompute pulse movement from archives without a simulator or route tree."""

import json
import re
import unittest
from hashlib import sha256

from surfing.layout.deck import shared
from surfing.routed_tracking import compare, fixture, local, measure


def load(case):
    return json.loads(measure.path(case).read_bytes())


class RoutedTracking(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.design = compare.connected.circuit("dot4_cut2", 640)
        cls.graph = cls.design["graph"]
        cls.cases = {case: load(case) for case in fixture.CASES}
        cls.summary = compare.report(cls.cases)

    def test_perturbation(self):
        before = "Xb0_0 pin_xb0_0_a pin_xb0_0_b b0_0 vdd surf_tap_240"
        deck = self.design["deck"] + "\n" + before + "\n"
        original = deck.split("Vclk clk 0 ", 1)[1].split("\n\n", 1)[0]
        for shift in (-20, 0, 20):
            updated = fixture.launch(deck, shift)
            self.assertTrue(updated.startswith(self.design["deck"]))
            rows = updated.split("Vtarget target 0 ", 1)[1].split("\nEperturb", 1)[0]
            for j, (x, y) in enumerate(
                zip(original.splitlines()[1:], rows.splitlines()[1:], strict=True)
            ):
                want = x.split()
                if j in (1, 3, 5):
                    for k in (1, 3):
                        want[k] = f"{float(want[k][:-1]) + shift}p"
                self.assertEqual(want, y.split())
            self.assertIn("Eperturb injection pin_xb0_0_a target clk 1", updated)
            self.assertIn(before.replace("pin_xb0_0_a", "injection"), updated)

    def test_boost_only(self):
        lib = shared((fixture.HERE.parent / "autocell/tight.spice").read_text())
        deck = self.design["deck"]
        d = {"graph": self.graph, "deck": deck, "cell_files": {"tight.spice": lib}}
        fixture.disable_boost(d)
        ids = [64, 80, 96, 112, 129, 130, 173, 228, 245, 258, 271, 283, 294]
        self.assertEqual([n["id"] for n in fixture.cone(self.graph)], ids)
        for orig, new in zip(deck.splitlines(), d["deck"].splitlines(), strict=True):
            gate = re.match(r"^Xg(\d+) ", orig)
            self.assertEqual(orig + ("_clamp" if gate and int(gate[1]) in ids else ""), new)
        clamped = d["cell_files"]["tight.spice"]
        self.assertTrue(clamped.startswith(lib))
        for kind in ("sand", "sxor3", "sxor", "sbuf"):

            def cell(data, suffix, kind=kind):
                return re.search(
                    rf"^\.subckt {kind}{suffix} .*?^\.ends$", data, re.MULTILINE | re.DOTALL
                )[0]

            old = cell(lib, "").splitlines()
            new = cell(clamped, "_clamp").splitlines()
            changed = []
            for before, after in zip(old[1:], new[1:], strict=True):
                if before == after:
                    continue
                exp = before.split()
                self.assertEqual(exp[2], "fast")
                self.assertIn("nfet", exp[5])
                self.assertIn("w=0.8", exp)
                changed.extend({exp[1], exp[3]} - {"vdd"})
                exp[2] = "0"
                self.assertEqual(after.split(), exp)
            self.assertCountEqual(changed, ["yt", "yf"])
        ref = json.loads(measure.REF.read_bytes())
        for case, row in self.cases.items():
            disabled = case.startswith("no_boost_")
            self.assertEqual(row["clamped"], ids if disabled else [])
            expected = ref["includes_sha256"].copy()
            expected["tight.spice"] = sha256((clamped if disabled else lib).encode()).hexdigest()
            self.assertEqual(expected, row["includes_sha256"])

    def test_route_pulses_and_values(self):
        ref = json.loads(measure.REF.read_bytes())
        for key in ("samples_sha256", "deck_sha256", "quality", "timing", "common_q_bands_ps"):
            self.assertEqual(self.cases["base"][key], ref[key])
        expected = [0, 900, 123, 552, 471, 471]
        for case, r in self.cases.items():
            with self.subTest(case=case):
                self.assertEqual(r["case"], case)
                shift = fixture.SHIFTS.get(case.removeprefix("no_boost_"), 0)
                self.assertEqual(r["root_shift_ps"], shift)
                pin = "pin_xb0_0_a" if case == "base" else "injection"
                for edge in ("rise_ps", "fall_ps"):
                    signal = r["crossings"][pin][edge]
                    root = r["crossings"]["clk"][edge]
                    for j, (stamp, origin) in enumerate(zip(signal, root, strict=True)):
                        delta = shift if edge == "rise_ps" and j in fixture.MOVED else 0
                        self.assertAlmostEqual(stamp, origin + delta, delta=0.5)
                for key in (
                    "annotation",
                    "source",
                    "step_ps",
                    "temperature_c",
                    "corner",
                    "supply_v",
                    "data_offset_ps",
                    "ngspice",
                    "coverage",
                ):
                    self.assertEqual(r[key], ref[key])
                truth = compare.validate(self.graph, r)
                self.assertEqual(
                    [
                        sum(t[i] << bit for bit, i in enumerate(self.graph["outputs"]))
                        for t in truth
                    ],
                    expected,
                )
                self.assertEqual(r["verdict"], "pass")
                self.assertFalse(r["errors"])
                self.assertFalse(r["launch"]["failures"])
                self.assertFalse(r["timing"]["failures"])
                self.assertEqual(len(r["tx_lead_ps"]), 5)
                self.assertGreater(min(r["tx_lead_ps"]), 0)
                counts = {
                    "taps": 72,
                    "timing": 1644,
                    "transmitters": 384,
                    "gates": 1452,
                    "logic_inputs": 3204,
                    "receiver_inputs": 60,
                }
                for group, count in counts.items():
                    q = r["quality"][group]
                    self.assertEqual(q["observed_rises"], count)
                    self.assertEqual(q["incomplete_groups"], 0)
                    self.assertLess(q["max_reset"]["volts"], 0.18)
                    self.assertGreater(q["min_peak"]["volts"], 1.62)
                self.assertGreaterEqual(min(r["guard_ps"]), 20)
                self.assertIn(1920, r["guarded_read_ps"])
                self.assertEqual([x["delay_ps"] for x in r["reads"]], [1900, 1920, 1940])
                for x in r["reads"]:
                    self.assertEqual(x["bad_bits"], 0)
                    self.assertEqual([int(w["high"], 16) for w in x["reads"]], expected)
                    self.assertTrue(all(int(w["unknown"], 16) == 0 for w in x["reads"]))

    def test_controls(self):
        archived = json.loads((fixture.HERE / "results.json").read_bytes())
        self.assertEqual(self.summary, archived)
        for null in ("null", "null_still"):
            for key in ("tx", "rx", "q"):
                self.assertLess(self.summary[null][key]["high"], 0.1)
        for kind in ("assisted", "clamped"):
            r = self.summary[kind]
            m = r["moved"]
            self.assertGreater(m["launch_tap"]["low"], 39)
            self.assertLess(m["launch_tap"]["high"], 41)
            self.assertLess(m["spine_input"]["high"], 0.1)
            self.assertGreater(m["tx"]["median"], 38)
            self.assertLess(r["still"]["tx"]["high"], 1)
            self.assertEqual(m["q"]["events"], 9)
            self.assertEqual(m["rx"]["events"], 30)
            self.assertEqual(len(r["bit0_fs"]), 39)
        assisted = self.summary["assisted"]["moved"]
        self.assertLess(assisted["rx"]["high"], 10)
        self.assertLess(assisted["q"]["high"], 10)
        self.assertLess(assisted["levels"][-1]["drive"]["median"], 4)
        clamped = self.summary["clamped"]["moved"]
        self.assertLess(assisted["rx0"]["median"], clamped["rx0"]["median"])
        self.assertLess(clamped["rx0"]["median"], clamped["tx"]["median"] / 2)

    def test_local_replay(self):
        ref = self.cases["base"]
        replay = json.loads((fixture.HERE / "replay.json").read_bytes())
        self.assertEqual(replay["source_sha256"], ref["samples_sha256"])
        self.assertEqual(len(replay["nearest"]), 8)
        self.assertLess(max(d for p, d in replay["nearest"].values()), 3.2)
        rows = replay["cases"]
        self.assertEqual(replay["summary"], local.summarize(ref, rows))
        self.assertLess(replay["summary"]["64"]["max_replay_error_ps"], 0.1)
        self.assertGreater(replay["summary"]["64"]["release"]["median_ps"], 6)
        self.assertGreater(replay["summary"]["64"]["boost"]["median_ps"], 2)
        self.assertLess(replay["summary"]["294"]["max_replay_error_ps"], 0.1)
        self.assertTrue(
            all(
                abs(x) < 0.15
                for m in local.MODES[1:]
                for x in replay["summary"]["294"][m]["delta_ps"]
            )
        )
        for i in (64, 294):
            want = [int(x > 0) for x in ref["rise_fs"]["drivers"][i]]
            control = rows["control0"]["cells"][str(i)]
            for mode in local.MODES:
                for offset in (0,) if mode == "control" else (-20, 20):
                    cell = rows[mode + str(offset)]["cells"][str(i)]
                    self.assertEqual(cell["rail"], want)
                    self.assertGreater(cell["min_peak_v"], 1.62)
                    for gate in ("release", "boost"):
                        for edge in ("rise_ps", "fall_ps"):
                            move = offset if mode in (gate, "both") and edge == "rise_ps" else 0
                            for a, b in zip(control[gate][edge], cell[gate][edge], strict=True):
                                self.assertAlmostEqual(b - a, move, delta=0.01)

    def test_split_connections(self):
        lib = shared((fixture.HERE.parent / "autocell/tight.spice").read_text())
        for kind in ("sand", "sbuf"):
            block = local.split(lib, kind)
            joined = block.replace(kind + "_split", kind).replace(" release boost\n", "\n")
            self.assertEqual(joined.count(" release "), 2)
            self.assertEqual(joined.count(" boost "), 2)
            joined = joined.replace(" release ", " fast ").replace(" boost ", " fast ")
            self.assertIn(joined, lib)

    def test_local_timestep(self):
        ref = self.cases["base"]
        original = json.loads((fixture.HERE / "replay.json").read_bytes())
        fine = json.loads((fixture.HERE / "replay_step1.json").read_bytes())
        self.assertEqual((original["timestep_ps"], fine["timestep_ps"]), (2, 1))
        self.assertEqual(original["source_sha256"], fine["source_sha256"])
        self.assertEqual(original["nearest"], fine["nearest"])
        self.assertEqual(fine["summary"], local.summarize(ref, fine["cases"]))
        for i in ("64", "294"):
            for mode in local.MODES[1:]:
                a = original["summary"][i][mode]
                b = fine["summary"][i][mode]
                self.assertAlmostEqual(a["median_ps"], b["median_ps"], delta=0.0051)
                for x, y in zip(a["delta_ps"], b["delta_ps"], strict=True):
                    self.assertAlmostEqual(x, y, delta=0.0101)

    def test_enable(self):
        self.assertEqual(compare.enable("sand", 0, (-3, -5)), 3)
        self.assertEqual(compare.enable("sand", 1, (4, 9)), 9)
        self.assertEqual(compare.enable("smaj", 0, (-4, -7, -3)), 4)
        self.assertEqual(compare.enable("smaj", 1, (2, -9, 3)), 3)
        self.assertEqual(compare.enable("sxor3", 0, (-2, 3, 11)), 11)
        self.assertEqual(compare.enable("sbuf", 0, (-42,)), 42)


if __name__ == "__main__":
    unittest.main()
