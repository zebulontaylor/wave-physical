"""Offline checks for the generated geometry, netlist checker and pulse traces."""

from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from surfing.arithmetic import add2
from surfing.macro import extract, measure, mul2, run
from surfing.macro.route import Adder, HEIGHT, HERE


class Circuits(unittest.TestCase):
    def test_pins_and_parallel_devices(self):
        p = ("p", 1, 2, ("out", "in", "vdd", "vdd"))
        n = ("n", 1, 1, ("out", "in", "0", "0"))
        split = [("p", 1, 1, ("vdd", "in", "out", "vdd"))]*2
        low = ("n", 1, 1, ("vss", "in", "out", "vss"))
        signals = ["out", "in", "vdd", "vss"]
        self.assertEqual(extract.match([p, n], [low]+split, signals)["vss"], "0")
        for bad in [("n", 1, 1, ("vss", "out", "in", "vss")),
                    ("n", 1, 1, ("vss", "in", "out", "vdd")),
                    ("n", 1, 2, low[-1])]:
            with self.assertRaises(ValueError):
                extract.match([p, n], [bad]+split, signals)

    def test_distributed_networks(self):
        self.assertEqual(extract.ff(".125p"), Decimal(125))
        self.assertEqual(extract.ff("0.5f"), Decimal(".5"))
        for bad in ("2", "-0.01f"):
            with self.assertRaises(ValueError):
                extract.ff(bad)
        self.assertEqual(extract.components({"a": {"a.t1"}, "a.t1": {"a"}}), {"a": 2})
        with self.assertRaisesRegex(ValueError, "Short"):
            extract.components({"a": {"b"}, "b": {"a"}})
        with self.assertRaisesRegex(ValueError, "Disconnected"):
            extract.components({"a": {"a.t1"}, "a.t1": {"a"}, "a.n2": set()})

    def test_pulse_loss(self):
        time = list(range(6))
        trace = {"edges": {"at": {"rise_ps": [1.5], "fall_ps": [3.5]}},
                 "pins": {"taps": []}}
        probes = {"loads": {"at.t1": "at"}}
        signal = {"at.t1": [0, 0, 1, 1, 0, 0]}
        self.assertEqual(measure.loads(trace, time, signal, probes, 1)["pulses"], 1)
        signal["at.t1"] = [0]*6
        with self.assertRaisesRegex(ValueError, "different rise"):
            measure.loads(trace, time, signal, probes, 1)

    def test_first_output_precedes_last_input(self):
        def pulse(*starts):
            return {"rise_ps": list(starts), "fall_ps": [v+4 for v in starts]}
        # A late old bit cannot hide an earlier one.
        trace = {"name": "add2", "deck_args": {"corner": "tt"}, "source": {"period_ps": 10},
                 "pins": {"taps": ["clk"], "inputs": [["at"], ["bt"]], "outputs": [["xt"], ["yt"]]},
                 "edges": {"clk": pulse(0, 10), "at": pulse(1, 11), "bt": pulse(2, 12),
                           "xt": pulse(11.5, 21.5), "yt": pulse(14, 24)}}
        self.assertEqual(measure.leads(trace), [-.5])
        trace["edges"]["xt"] = pulse(13, 23)
        self.assertEqual(measure.leads(trace), [1])

    def test_product(self):
        for w in range(16):
            bits = mul2.expected(w)
            self.assertEqual(sum(bits[f"p{i}"] << i for i in range(4)), (w & 3)*(w >> 2))


class Archive(unittest.TestCase):
    def geometry(self, macro, archive):
        g = archive["geometry"]
        self.assertEqual(g["drawing_sha256"], sha256(macro.script().encode()).hexdigest())
        self.assertEqual(g["cells"], len(macro.instances))
        self.assertEqual(g["routed_nets"], len(macro.routes))
        self.assertEqual(g["schematic_fets"], sum(len(gates) for _, _, gates in macro.instances.values()))
        self.assertEqual(g["cell_area_um2"], sum(c.width*HEIGHT for c, *_ in macro.instances.values())/1e6)
        self.assertEqual(g["footprint_um2"], macro.width*(len(macro.rows)*HEIGHT+340)/1e6)
        self.assertEqual(macro.labels.keys(), macro.terminals.keys() | {"vdd", "vss"})
        self.assertEqual(set(macro.routes), {k for k, v in macro.terminals.items() if len(v) > 1})
        self.assertEqual(g["magic_drc_errors"], 0)
        self.assertEqual(g["klayout_drc_items"], 0)
        for key in ("gds_roundtrip", "mos_graph_match", "rc_graph_match"):
            self.assertIs(g[key], True)
        self.assertGreater(g["rc_nodes"], g["nodes"])
        self.assertGreater(g["coupling_ff"], 0)
        self.assertGreater(g["total_ff"], g["coupling_ff"])
        for source, digest in archive["sources_sha256"].items():
            self.assertEqual(sha256((HERE.parent/source).read_bytes()).hexdigest(), digest, source)

    def clock_path(self, macro, trace):
        edges = trace["edges"]
        count = len(trace["source"]["words"])
        period = trace["source"]["period_ps"]
        for cell, ports, _ in macro.instances.values():
            if not cell.name.startswith("inv"):
                continue
            for before, after in (("fall_ps", "rise_ps"), ("rise_ps", "fall_ps")):
                src, dst = edges[ports["in"]][before], edges[ports["out"]][after]
                self.assertEqual(len(dst), count, ports["out"])
                for a, b in zip(src, dst, strict=True):
                    self.assertTrue(0 < b-a < period/2, ports["out"])

    def pulse_trace(self, macro, row, expected, negative=False):
        file = HERE/"traces"/(row["name"]+".json")
        self.assertEqual(row["trace_sha256"], sha256(file.read_bytes()).hexdigest())
        trace = json.loads(file.read_text())
        self.assertEqual(set(trace["edges"]), set(macro.terminals))
        self.assertEqual(row["deck_sha256"], trace["deck_sha256"])
        self.clock_path(macro, trace)
        source = trace["source"]
        words = [expected(w) for w in source["words"]]
        period = source["period_ps"]
        self.assertEqual(row["period_ps"], period)
        self.assertEqual(row["launches"], len(words))
        self.check_polarity(trace, words)
        if negative:
            self.assertFalse(row["passed"])
            self.assertRegex(row["reason"], r"^r4_2: runt at launch 0, peak 1\.[0-9]{3} V$")
            self.assertLess(float(row["reason"].split()[-2]), .9*add2.PVT[row["corner"]][0])
            self.assertEqual([v["word"] for v in add2.vectors(trace)["outputs"]], [4]*4)
            return trace
        self.assertTrue(row["passed"], row.get("reason"))
        self.assertEqual(row["q_sample_ps"], 2*period)
        lo, hi = row["q_window_ps"]
        self.assertLessEqual(lo, 2*period-20)
        self.assertGreaterEqual(hi, 2*period+20)
        self.assertGreater(row["tx_hold_ps"], 0)
        self.assertEqual(row["tx_overlap_ps"], measure.overlap(trace, add2.INPUTS))
        self.assertEqual(row["before_first_old_output_ps"], measure.leads(trace))
        self.assertEqual(row["output_words"], [v["word"] for v in add2.vectors(trace)["outputs"]])
        held = row["receiving_gates"]
        vdd = add2.PVT[row["corner"]][0]
        self.assertGreaterEqual(held["min_peak_v"], .9*vdd)
        self.assertLessEqual(held["max_low_v"], .1*vdd)
        if trace["name"] == "add2":
            stages = add2.stages(trace["deck_args"]["links"])
            overlap = measure.overlap(trace, ("lo", "cy"))
            self.assertEqual(row["half_adder_overlap_ps"], overlap)
        else:
            stages = mul2.STAGES
            overlap = measure.overlap(trace, [f"m{i}" for i in range(4)])
            self.assertEqual(row["partial_product_overlap_ps"], overlap)
        self.assertAlmostEqual(row["overlap_ps"], max(0, min(overlap)), delta=.001)
        self.assertEqual(row["old_arithmetic_high"], measure.live_arithmetic(trace, stages))
        return trace

    def check_polarity(self, trace, words):
        clocks = ["clk"]+trace["pins"]["taps"]
        pulses = {}
        for k in clocks+list(words[0]):
            events = pulses[k] = add2.events(trace, [k] if k in clocks else add2.rails(k))
            self.assertEqual(len(events), len(words))
            for i, (a, b, pin) in enumerate(events):
                self.assertEqual(pin, k if k in clocks else k+("t" if words[i][k] else "f"))
                self.assertLess(a, b)
                if i:
                    self.assertLess(events[i-1][1], a)
        if trace["name"] == "add2":
            period = trace["source"]["period_ps"]
            roots = [500+i*period for i in range(len(words))]
            add2.check_order(trace["deck_args"], roots, words, clocks, pulses)

    def test_adder(self):
        self.check_adder(False)

    def test_eight(self):
        self.check_adder(True)

    def check_adder(self, eight):
        archive = json.loads((HERE/("eight.json" if eight else "results.json")).read_text())
        macro = Adder(links=5 if eight else run.LINKS)
        self.geometry(macro, archive)
        self.assertEqual(archive["sources_sha256"], run.sources())
        rows = {r["name"]: r for r in archive["runs"]}
        self.assertEqual(set(rows), {a["name"] for a, _ in run.trials(eight)})
        traces = {}
        for args, controls in run.trials(eight):
            name = args["name"]
            with self.subTest(name=name):
                trace = self.pulse_trace(macro, rows[name], lambda w: add2.expected(w, args["links"]),
                                         negative=eight and not controls["assisted"])
                traces[name] = trace
                self.assertEqual(trace["deck_args"], args)
                self.assertEqual(trace["controls"], controls)
                if not controls["shift_mv"]:
                    self.assertEqual(sorted(args["words"]), list(range(16)))
                    self.assertGreater(min(rows[name]["half_adder_overlap_ps"]), 0)
                    if eight:
                        self.assertGreater(min(rows[name]["before_first_old_output_ps"]), 0)
                        for active in rows[name]["old_arithmetic_high"]:
                            self.assertEqual({pin[:-1] for pin in active}, {"prop", "gen"})
        prefix = "eight_" if eight else ""
        for field, relative in (("stage_spread_ps", False), ("stage_relative_spread_ps", True)):
            spread = archive[field]
            self.assertEqual(set(spread), {"on"} if eight else {"on", "off"})
            for key, saved in spread.items():
                self.assertEqual(saved, run.contrast(traces[prefix+key+"_early"],
                                                     traces[prefix+key+"_late"], relative))
            self.assertLess(spread["on"][-1], spread["on"][0])
            if not eight:
                self.assertLess(spread["on"][-1], spread["off"][-1])

    def test_multiplier(self):
        archive = json.loads((HERE/"mul2.json").read_text())
        macro = mul2.Multiplier()
        self.geometry(macro, archive)
        row, = archive["runs"]
        trace = self.pulse_trace(macro, row, mul2.expected)
        self.assertEqual(sorted(trace["source"]["words"]), list(range(16)))
        self.assertGreater(min(row["partial_product_overlap_ps"]), 0)

    def test_resolution(self):
        from surfing.macro import refine
        report = json.loads((HERE/"resolution.json").read_text())
        self.assertEqual(report["source_sha256"], sha256((HERE/"refine.py").read_bytes()).hexdigest())
        self.assertEqual(report["reference_sha256"], sha256((HERE/"eight.json").read_bytes()).hexdigest())
        self.assertEqual((HERE/"relay.svg").read_text(), refine.waveform(report))
        rows = {row["name"]: row for row in report["runs"]}
        self.assertEqual(len(rows), 8)
        traces = {}
        for name, row in rows.items():
            path = HERE/"traces"/(name+".json")
            self.assertEqual(row["trace_sha256"], sha256(path.read_bytes()).hexdigest())
            trace = traces[name] = json.loads(path.read_text())
            original = rows[name.removesuffix("_2ps")]
            self.assertEqual(row["electrical_sha256"], original["electrical_sha256"])
            self.assertEqual(row["deck_sha256"], trace["deck_sha256"])
            self.assertEqual(row["step_ps"], 2 if name.endswith("_2ps") else 6)
            self.assertEqual(row["step_ps"], trace["deck_args"]["step"])
            self.assertEqual(row["output_words"], [4]*4)
            self.check_polarity(trace, [add2.expected(7, 5)]*4)
            self.assertEqual(row["q"]["q_sample_ps"], 1830)
            self.assertGreaterEqual(row["q"]["q_min_swing_v"], 1.62)
            assist = trace["controls"]["assisted"]
            self.assertEqual(row["metal_passed"], assist)
            wave = row["first_relay_pulse"]
            peak = max(wave["r4_2t"])
            self.assertEqual(peak >= 1.62, assist)
            if assist:
                self.assertEqual(row["weak"], [])
            else:
                self.assertEqual([(w["rail"], w["launch"]) for w in row["weak"]],
                                 [("r4_2t", i) for i in range(4)])
                self.assertEqual(peak, row["weak"][0]["peak_v"])
        for mode in ("on", "off"):
            for step in (2, 6):
                pair = report["pairs"][f"{mode}_{step}ps"]
                suffix = "_2ps" if step == 2 else ""
                a, b = [traces[f"eight_{mode}_{key}{suffix}"] for key in ("early", "late")]
                self.assertEqual(pair["stage_spread_ps"], run.contrast(a, b))
                self.assertEqual(pair["stage_relative_spread_ps"], run.contrast(a, b, True))
                for key, pos in (("tx", 0), ("output", -1)):
                    lo, hi = pair[key+"_sample_interval_ps"]
                    self.assertTrue(lo <= pair["stage_spread_ps"][pos] <= hi)
        fine = report["pairs"]["on_2ps"]
        self.assertLess(fine["output_sample_interval_ps"][1], fine["tx_sample_interval_ps"][0])


if __name__ == "__main__":
    unittest.main()
