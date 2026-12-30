"""Exercise the connected SPICE builder and check saved measurements offline."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from surfing.tile.run import CORNERS, GROUPED_PS, HERE, SURF, WORDS, design, graph, variant
from surfing.tile.measure import Reject, check_pair, check_q, expected
from surfing.tile.shifts import devices, perturb, verify
from surfing.tile.trace import edges, events
from surfing.tile.witness import circuit


class Deck(unittest.TestCase):
    def test_sources_and_loads(self):
        for name, count, spines in [("dot4", 452, 1), ("tile", 1936, 4)]:
            d = design(name)
            g, deck, pins = d["graph"], d["deck"], d["pins"]
            sources = set(re.findall(r"^V(\w+) ", deck, re.M))
            self.assertEqual(sources, {"dd", "clk", "clear", *(f"d{i}" for i in g["inputs"])})
            self.assertEqual(deck.count(" vdd surf_tx\n"), len(g["inputs"]))
            self.assertEqual(deck.count(" vdd surf_rx\n"), len(g["outputs"]))
            self.assertEqual(deck.count(" vdd surf_tap "), spines*(g["depth"]+1))
            self.assertEqual(len(pins["spines"]), spines)
            self.assertEqual(len(g["nodes"]), count)
            self.assertEqual(len(re.findall("^Xg", deck, re.M)), count)
            self.assertEqual(len(re.findall(r"^Cwire[tn]\d+ ", deck, re.M)),
                             2*(count+len(g["inputs"])))
            driven = Counter(re.findall(r"^R\S+ \S+ (f\d+) ", deck, re.M))
            self.assertEqual(driven, Counter(n for row in pins["leaves"] for n in row))

    def test_threshold_split(self):
        d = variant("tile", "grouped")
        want = devices(d, 25, 0, True, True)
        self.assertEqual(Counter(want.values()), {0.025: 4240, -0.025: 4240})
        self.assertEqual(devices(d, -25, 0, True, True), {k:-v for k, v in want.items()})
        for offset in (-25, 25):
            shifted = perturb(d, offset, 0, True, True)
            without_offsets = re.sub(r"^(?:alter|print) @m\..*\n", "", shifted["deck"], flags=re.M)
            self.assertEqual(without_offsets, d["deck"])
            self.assertEqual(shifted["source"], d["source"])
        owner = {i: j//10 for j, i in enumerate(d["graph"]["outputs"])}
        for gate in reversed(d["graph"]["nodes"]):
            i = gate["id"]
            for arg in gate["args"]:
                if gate["level"] > 1:
                    self.assertEqual(owner.setdefault(arg, owner[i]), owner[i])
        for path, shift in want.items():
            i = int(path.split(".")[1][2:])
            self.assertEqual(shift, .025 if owner[i] < 2 else -.025)
        d = perturb(design("dot4"), 0, -25)
        log = "\n".join(f"{k} = {v}" for k, v in devices(d, 0, -25, False).items())
        verify(d, log)
        with self.assertRaises(ValueError):
            verify(d, log.split("\n", 1)[1])

    def test_variants(self):
        for name in WORDS:
            d = variant(name, "sized")
            g = d["graph"]
            loads = Counter(i for gate in g["nodes"] for i in gate["args"])
            expected_count = sum(loads[n["id"]] == 2 for n in g["nodes"])
            self.assertEqual(d["deck"].count(" fo=2\n"), expected_count)
            for word in d["source"]["words"]:
                bits = expected(g, word)
                result = sum(bits[i] << j for j, i in enumerate(g["outputs"]))
                self.assertEqual(result, graph.reference(name, word))

    def test_off_keeps_timing_network(self):
        d = design("dot4", assist=False)
        self.assertEqual(len(re.findall(r"^Cpadf\d+ ", d["deck"], re.M)), 452)
        pins = re.findall(r"^Xg\d+ .* (\S+) t\d+ n\d+ ", d["deck"], re.M)
        self.assertEqual(pins, ["0"]*452)


class Measurements(unittest.TestCase):
    def test_matched_variation(self):
        base = json.loads((HERE / "grouped/tile.json").read_text())
        shifted = json.loads((HERE / "grouped/tile_data25_timing0_split_arith.json").read_text())
        self.assertEqual(shifted["variation"], dict(data_mv=25, timing_mv=0, split=True,
                                                    arith_only=True, count=8480))
        for key in ("source", "pins", "includes_sha256", "step_ps", "supply_v", "temperature_c"):
            self.assertEqual(shifted[key], base[key])
        for begin, expected in ((0, (0.7, 4.7)), (20, (-4.8, -0.7))):
            delay = [b["rise_ps"][i]-a["rise_ps"][i]
                     for a, b in zip(base["outputs"], shifted["outputs"], strict=True)
                     for i in range(begin, begin+20)]
            self.assertEqual(len(delay), 120)
            self.assertEqual((round(min(delay), 1), round(max(delay), 1)), expected)

    def test_tile_burst(self):
        base = json.loads((HERE / "v1b/tile.json").read_text())
        packed = [w["word"] for w in base["q"]]
        self.assertEqual([[(w >> i) & 1023 for i in (0, 10, 20, 30)] for w in packed],
                         [[0]*4, [900]*4, [123]*4, [504, 540, 552, 468],
                          [519, 483, 471, 555], [519, 483, 471, 555]])
        for i in (1, 3):
            self.assertEqual(packed[i] ^ packed[i+1], (1 << 40) - 1)
        cases = [json.loads(p.read_text()) for p in (HERE / "grouped").glob("tile*.json")]
        nominal = {r["timing"]["corner"] for r in cases if not r["variation"]}
        self.assertEqual(nominal, set(CORNERS))
        for case in [base, *cases]:
            self.assertEqual(case["source"]["words"], base["source"]["words"])
            self.assertEqual(case["pins"], base["pins"])
            self.assertGreater(case["supply_energy_pj"], 0)
            self.assertEqual(sum(len(row) for row in case["pins"]["leaves"]), 2000)
            self.assertEqual([w["word"] for w in case["q"]], packed)
            for wave in case["overlap"]:
                self.assertGreater(wave["before_first_old_output_ps"], 0)
                self.assertGreater(wave["old_arithmetic_high"], 0)
                self.assertGreater(wave["old_arithmetic_pending"], 0)

    def test_ff_repair(self):
        old = json.loads((HERE / "dot4_ff.json").read_text())
        for period, suffix in ((700, ""), (600, "_period600")):
            revised = json.loads((HERE / f"repair/dot4_ff{suffix}.json").read_text())
            self.assertEqual(revised["source"]["words"], old["source"]["words"])
            self.assertEqual([q["word"] for q in revised["q"]], [0, 900, 333, 155])
            parent = [events([f"t{x}", f"n{x}"], revised["edges"]) for x in (464, 466)]
            overlap = [min(t+w, u+v)-max(t, u)
                       for (t, w, _), (u, v, _) in zip(*parent, strict=True)]
            self.assertEqual(len(overlap), 4)
            self.assertGreater(min(overlap), 62)
            for wave in revised["overlap"]:
                if period == 600:
                    self.assertGreater(wave["before_first_old_output_ps"], 50)
                    self.assertGreater(wave["old_arithmetic_high"], 0)
                    self.assertGreater(wave["old_arithmetic_pending"], 0)
                else:
                    self.assertLess(wave["before_last_old_output_ps"], 0)

    def test_pair_rejects_missing_reset(self):
        signals = dict(t=[0, 1, .4, 0, 0], n=[0, 0, .4, 1, 0])
        time = list(range(5))
        pair = ("t", "n")
        traces = {pin: edges(time, signal, .5) for pin, signal in signals.items()}
        seq = events(pair, traces)
        self.assertEqual([bit for t, w, bit in seq], [1, 0])
        with self.assertRaises(Reject):
            check_pair(pair, seq, signals, time, 1)

    def test_receiver_wrong_index(self):
        signals = dict(t=[0, 1, 0, 0, 0], n=[0]*5, q=[0, 0, 1, 1, 1])
        time = list(range(5))
        traces = {pin: edges(time, signal, .5) for pin, signal in signals.items()}
        pins = dict(outputs=[["t", "n"]], q=["q"])
        check_q(time, signals, traces, pins, [1], [3], 1)
        with self.assertRaises(Reject):
            check_q(time, signals, traces, pins, [0], [3], 1)
        traces["q"]["rise_ps"].append(2.75)
        with self.assertRaises(Reject):
            check_q(time, signals, traces, pins, [1], [3], 1)

    def test_tt_witness(self):
        r = json.loads((HERE / "witness/dot4_tt.json").read_text())
        d = circuit("dot4")
        self.assertEqual(r["source"], d["source"])
        self.assertEqual(r["deck_sha256"], sha256(d["deck"].encode()).hexdigest())
        self.assertEqual([w["replay_launch"] for w in r["witnesses"]], [104, 3552])
        roots = r["edges"]["clk"]["rise_ps"]
        expected_words = [graph.reference("dot4", w) for w in r["source"]["words"]]
        self.check_failure(r, roots, expected_words)
        for row in r["witnesses"]:
            self.assertEqual(row["gate"], 474)
            for pin, pulse in row["edges"].items():
                for key in ("rise_ps", "fall_ps", "peak_v"):
                    self.assertEqual(pulse[key], r["edges"][pin][key])
        corrected = json.loads((HERE / "witness/dot4_tt_repair.json").read_text())
        d = circuit("dot4", repair=True)
        self.assertEqual(corrected["deck_sha256"], sha256(d["deck"].encode()).hexdigest())
        self.assertEqual(corrected["source"], r["source"])
        self.assertEqual([x["word"] for x in corrected["q"]], expected_words)
        for wave in corrected["overlap"]:
            self.assertGreater(wave["before_first_old_output_ps"], 0)
        for row in corrected["witnesses"]:
            pulse = row["edges"]
            launch = row["launch"]
            a, b, out = [events([f"t{x}", f"n{x}"], pulse)[launch] for x in (464, 466, 474)]
            common = min(a[0]+a[1], b[0]+b[1]) - max(a[0], b[0])
            self.assertEqual(round(common, 3), row["input_overlap_ps"])
            self.assertGreater(common, 96)
            self.assertEqual((out[1], out[2]), (row["output_width_ps"], 0))

    def test_archive(self):
        paths = list(HERE.glob("*.json"))
        self.assertIn(HERE / "dot4.json", paths)
        for subdir in ("v1b", "tapered", "sized", "repair", "grouped"):
            paths.extend((HERE / subdir).glob("*.json"))
        for path in paths:
            with self.subTest(path=path):
                self.check_saved(path)

    def check_saved(self, path):
        r = json.loads(path.read_text())
        rev = "v1" if path.parent == HERE else path.parent.name
        name, corner = r["name"], r["timing"]["corner"]
        vdd, temp, period, step = CORNERS[corner]
        if rev == "grouped":
            period = GROUPED_PS[corner]
        if "_period" in path.stem:
            self.assertEqual(rev, "repair")
            period = GROUPED_PS[corner]
            self.assertTrue(path.stem.endswith(f"_period{period}"))
        d = variant(name, rev, corner=corner, period=period)
        if r.get("variation"):
            cfg = r["variation"]
            d = perturb(d, cfg["data_mv"], cfg["timing_mv"], cfg["split"], cfg["arith_only"])
        self.assertEqual(d.get("variation"), r.get("variation"))
        self.assertEqual(d["wn"], r["spine_wn_um"])
        for attr in ("tapered", "sized", "by_output", "assist"):
            self.assertEqual(d[attr], r[attr])
        self.assertEqual(d["energy"], r["supply_energy_pj"] is not None)
        self.assertEqual(sha256(d["deck"].encode()).hexdigest(), r["deck_sha256"])
        for lib in d["libs"]:
            self.assertEqual(sha256((SURF/lib).read_bytes()).hexdigest(),
                             r["includes_sha256"][Path(lib).name])
        self.assertEqual([r["supply_v"], r["temperature_c"], r["step_ps"]], [vdd, temp, step])
        self.assertEqual(r["source"], d["source"])
        self.assertEqual(r["pins"], d["pins"])
        self.assertEqual(r["timing"]["period_ps"], period)
        words = r["source"]["words"]
        results = [graph.reference(name, word) for word in words]
        roots = [r["source"]["rise_ps"]+period*j for j in range(len(words))]
        self.assertEqual(r["edges"]["clk"]["rise_ps"], roots)
        for row in r["pins"]["spines"]:
            previous = roots
            for tap in row:
                waveform = r["edges"][tap]
                self.assertEqual(len(waveform["rise_ps"]), len(words))
                for start, end, peak, prev in zip(waveform["rise_ps"], waveform["fall_ps"],
                                                   waveform["peak_v"], previous, strict=True):
                    self.assertTrue(prev < start < end < prev+period)
                    self.assertGreaterEqual(peak, .9*vdd)
                previous = waveform["rise_ps"]
        if "failure" in r:
            self.check_failure(r, roots, results)
            return
        for side, want in (("inputs", words), ("outputs", results)):
            self.assertEqual([t["word"] for t in r[side]], want)
            for i, pair in enumerate(d["pins"][side]):
                got = events(pair, r["edges"])
                self.assertEqual(got, [(t["rise_ps"][i], t["width_ps"][i], w>>i & 1)
                                       for t, w in zip(r[side], want, strict=True)])
        for sample, word, t in zip(r["q"], results, roots, strict=True):
            self.assertEqual(sample["word"], word)
            self.assertEqual(sample["time_ps"], t+2*period)
            low, high = sample["stable_ps"]
            self.assertTrue(low < sample["time_ps"] < high)
        self.assertEqual(len(r["overlap"]), len(words)-1)
        for j, row in enumerate(r["overlap"]):
            self.assertGreater(row["old_gates_high"], 0)
            low, high = row["input_span_ps"]
            tx = r["inputs"][j+1]["rise_ps"]
            output = r["outputs"][j]["rise_ps"]
            self.assertEqual((low, high), (min(tx), max(tx)))
            self.assertEqual(row["before_first_old_output_ps"], round(min(output)-high, 3))
            self.assertEqual(row["before_last_old_output_ps"], round(max(output)-high, 3))
            self.assertTrue(row["witness"]["rise_ps"] < low <= high < row["witness"]["fall_ps"])
        self.assertEqual([level["count"] for level in r["levels"]], list(map(len,d["pins"]["leaves"])))
        for stage in r["levels"]:
            self.assertGreaterEqual(min(stage["min_fast_peak_v"], stage["min_data_peak_v"]), .9*vdd)
            self.assertGreater(stage["min_low_gap_ps"], 0)
            self.assertLess(stage["max_inactive_v"], .5*vdd)


    def check_failure(self, report, roots, results):
        self.assertEqual(report["name"], "dot4")
        index = {"tt": (2, 6), "ff": (1, 3)}[report["timing"]["corner"]]
        err, traces = report["failure"], report["edges"]
        self.assertEqual(err["kind"], "rail")
        self.assertEqual(err["nodes"], ["t474", "n474"])
        self.assertEqual(err["expected_words"], results)
        self.assertEqual([word ^ got for word, got in zip(results, err["stored_words"], strict=True)],
                         [256 if j in index else 0 for j in range(len(results))])
        parent = [events([f"t{x}", f"n{x}"], traces) for x in (464, 466)]
        overlap = [round(min(t+w, u+v)-max(t, u), 3)
                   for (t, w, _), (u, v, _) in zip(*parent, strict=True)]
        self.assertEqual(err["input_overlap_ps"], overlap)
        self.assertEqual(len(events(err["nodes"], traces)), len(roots)-2)
        for i, t in enumerate(roots):
            center = t+2*report["source"]["period_ps"]
            stored = 0
            for bit, name in enumerate(report["pins"]["q"]):
                signal = traces[name]
                value = sum(at < center for at in signal["rise_ps"])
                value -= sum(at < center for at in signal["fall_ps"])
                self.assertIn(value, (0, 1))
                stored |= value << bit
            self.assertEqual(stored, err["stored_words"][i])
            peak = max(row[i] for row in err["peak_v"].values())
            self.assertEqual(peak < report["supply_v"]/2, stored != results[i])


if __name__ == "__main__":
    unittest.main()
