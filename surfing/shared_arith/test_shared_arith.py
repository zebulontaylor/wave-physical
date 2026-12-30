"""Replay the physical checks and test every legal partial input assignment."""

from itertools import product
import json
from pathlib import Path
import sys
import unittest
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from surfing.shared_arith import compile as layout
from surfing.shared_arith import screen
from surfing.shared_arith.screen import HERE, digest

REPORT = json.loads((HERE/"shared.json").read_text())


def connected(devices, root):
    """Reach both directions of each conducting switch."""
    reached = {root}
    while True:
        before = len(reached)
        for d in devices:
            if d.d in reached or d.s in reached:
                reached.update((d.d, d.s))
        if len(reached) == before:
            return reached


class SharedAdder(unittest.TestCase):
    def test_generated_cell(self):
        self.assertEqual(digest(layout.source().encode()), REPORT["schematic_sha256"])
        for name, expected in REPORT["sha256"].items():
            self.assertEqual(digest((HERE/name).read_bytes()), expected)
        with layout.settings():
            placement, cell, _, stats, _ = layout.compile_cell(
                [HERE.parent/"and.spice", HERE/"sfa.spice"], "sfa", {}, pitch=480, paired=False)
        info = REPORT["cells"]["sfa"]
        self.assertEqual(info["route"], stats)
        self.assertEqual(digest(cell.script().encode()), info["tcl_sha256"])
        self.assertEqual(cell.width, 31*460)
        self.assertEqual(len(placement.devices), 42)
        self.assertEqual((info["drc_errors"], info["access_drc_errors"], REPORT["abutment"]["items"]),
                         (0, 0, 0))
        self.assertTrue(info["mos_graph_match"] and info["gds_roundtrip_match"])

    def test_factored(self):
        report = json.loads((HERE/"factored.json").read_text())
        source = layout.majority_source()
        self.assertEqual(digest(source.encode()), report["schematic_sha256"])
        for name, expected in report["sha256"].items():
            self.assertEqual(digest((HERE/name).read_bytes()), expected)
        with TemporaryDirectory() as folder:
            path = Path(folder)/"source.spice"
            path.write_text(source)
            placement, cell, _, stats, _ = layout.compile_majority(
                [path], "smaj", {}, pitch=480, paired=False)
        info = report["cells"]["smaj"]
        self.assertEqual(info["route"], stats)
        self.assertEqual(digest(cell.script().encode()), info["tcl_sha256"])
        self.assertEqual(cell.width, 15*460)
        right_edge = placement.rows["upper"][-1].x + layout.fold.REACH + 145
        self.assertGreaterEqual(cell.width-right_edge, 340)
        self.assertEqual(len(placement.devices), 18)
        self.assertEqual((info["drc_errors"], info["access_drc_errors"], report["abutment"]["items"]),
                         (0, 0, 0))
        self.assertTrue(info["mos_graph_match"] and info["gds_roundtrip_match"])
        for bits in product((None, 0, 1), repeat=3):
            high = {p+"ft"[bit] for p, bit in zip("abc", bits) if bit is not None}
            low = connected([d for d in placement.devices if d.kind == "n" and d.g in high], "vss")
            self.assertEqual(low & {"gt", "gf"}, {"g"+"ft"[bit] for bit in (0,1)
                                                 if bits.count(bit) >= 2})

    def test_switches(self):
        files = [HERE.parent/"and.spice", HERE/"sfa.spice"]
        _, devices = layout.place._flatten(layout.place._read(files), "sfa", {})
        controls = [d for d in devices if d.g == "fast"]
        self.assertEqual(sorted(d.d if d.s == "vdd" else d.s for d in controls if d.kind == "n"),
                         ["kf", "kt", "sf", "st"])
        self.assertEqual({d.d for d in controls if d.kind == "p"},
                         {"gt", "gf", "u0", "u1", "v0", "v1"})
        # Precharged nodes start high. An incomplete input can only connect
        # a subset of the final evaluation paths. Bias currents need SPICE.
        for a, b, c in product((None, 0, 1), repeat=3):
            with self.subTest(a=a, b=b, c=c):
                high = {p+"ft"[bit] for p,bit in zip("abc",(a,b,c)) if bit is not None}
                low = connected([d for d in devices if d.kind == "n" and d.g in high], "vss")
                pullup = connected([d for d in devices if d.kind == "p" and d.g in low], "vdd")
                pulldown = connected([d for d in devices if d.kind == "n" and d.g != "fast"
                                      and (d.g in high or d.g[0] in "guv" and d.g not in low)], "vss")
                expected = set()
                if None not in (a, b, c):
                    expected = {"s"+"ft"[(a+b+c)%2], "k"+"ft"[(a+b+c)//2]}
                elif b == c and b is not None:
                    expected = {"k"+"ft"[b]}
                outputs = {"st","sf","kt","kf"}
                self.assertEqual(pullup & outputs, expected)
                self.assertEqual(pulldown & outputs, outputs - expected)

    def test_corrupted_waveforms(self):
        t = list(range(10))
        both = {"hi":[0,0,1,1,0,0,1,1,0,0], "lo":[0]*10}
        def passes(v):
            return screen.measure(t, v, ["hi","lo"], [1,1], [1,5], 4, 1)["passed"]
        self.assertTrue(passes(both))
        self.assertFalse(passes(both | {"hi":[0,0,1,1,.2,.2,1,1,0,0]}))
        self.assertFalse(passes(both | {"lo":both["hi"]}))
        self.assertFalse(passes(both | {"hi":[0,0,1,1,0,0,0,0,0,0]}))
        self.assertFalse(passes(both | {"hi":[0,0,1,1,0,0,.8,.8,0,0]}))

    def test_evidence(self):
        report = json.loads((HERE/"report.json").read_text())
        self.assertEqual(report["library_sha256"],
                         {name:digest(p.read_bytes()) for name,p in screen.LIBS.items()})
        self.assertEqual(report["device_sha256"], digest((HERE.parent/"and.spice").read_bytes()))
        self.assertEqual(set(report["cases"]), set(screen.CASES) | set(screen.LADDERS) | {"no_bias"})
        for case, rows in report["cases"].items():
            expected = {"pair", "sfa"}
            if case in (*screen.CASES, "adjacent"):
                expected.add("factored")
                self.assertTrue(rows["factored"]["passed"])
            self.assertEqual(set(rows), expected)
            self.assertEqual(rows["pair"]["model_sha256"], rows["sfa"]["model_sha256"])
            for lib, item in rows.items():
                deck, corner, _, _, groups, words = screen.circuit(lib, case)
                self.assertEqual(digest(deck.encode()), item["deck_sha256"])
                self.assertEqual(digest(screen.library(lib, case).encode()), item["cells_sha256"])
                self.assertEqual(len(item["levels"]), len(groups))
                self.assertEqual(item["passed"], all(r["passed"] for r in item["levels"].values()))
                supply = screen.CORNERS[corner].volts
                for row in item["levels"].values():
                    if row["passed"]:
                        self.assertLessEqual(row["max_assist_gap_v"], .1*supply)
                        self.assertGreaterEqual(min(row["min_recharge_v"], row["min_assist_v"]), .9*supply)
                        for key in ("carry","sum"):
                            m = row[key]
                            self.assertEqual(m["pulses"], len(words))
                            self.assertGreaterEqual(m["min_peak_v"], .9*supply)
                            self.assertLessEqual(m["max_gap_v"], .1*supply)
                            self.assertLess(m["max_quiet_v"], .5*supply)
        for case in ("wide", "early", "fast", "slow", "light", "loaded", "fine"):
            self.assertTrue(report["cases"][case]["sfa"]["passed"])
        for case in ("adjacent", "spaced", "heavy", "no_bias"):
            self.assertFalse(report["cases"][case]["sfa"]["passed"])
        self.assertTrue(report["cases"]["short"]["pair"]["passed"])
        self.assertFalse(report["cases"]["short"]["sfa"]["passed"])


if __name__ == "__main__":
    unittest.main()
