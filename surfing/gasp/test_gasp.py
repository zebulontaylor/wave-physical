"""Rebuild the decks offline and cross-check pulse and arithmetic records."""

from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.gasp import dot, run
from surfing.gasp.chain import chain
from surfing.area import estimate


class Topology(unittest.TestCase):
    def test_one_source(self):
        lines = chain(3, [4, 4, 3]).splitlines()
        self.assertEqual(lines[0], "Xfinject clk fp0 rst vdd inject")
        self.assertEqual(lines[-1], "Xfdrain fp3 vdd drain")
        self.assertFalse(any(line[0] == "V" for line in lines))
        for j in range(3):
            self.assertIn(f"Xf{j} fp{j} fp{j+1} f{j} rst vdd gasp", lines)
        self.assertIn("Cf2 f2 0 6f", lines)
        for depth, loads in [(0, []), (1, [1, 1]), (2, [1, -1])]:
            with self.assertRaises(ValueError):
                chain(depth, loads)

    def test_threshold_signs(self):
        values = run.shifts(25, 11)
        self.assertEqual(len(values), 213)
        self.assertEqual(values["@m.xf0.xsend.mfet[delvto]"], .025)
        self.assertEqual(values["@m.xf10.xn1.mfet[delvto]"], -.025)
        self.assertEqual(values["@m.xlo.x10.xtop.mfet[delvto]"], .025)
        clocked = run.shifts(-25, 11, True)
        self.assertEqual(len(clocked), 232)
        self.assertEqual(clocked["@m.xfclk13.xp.mfet[delvto]"], -.025)
        self.assertEqual(clocked["@m.xfneg0.xn.mfet[delvto]"], .025)
        self.assertEqual(clocked["@m.xlo.x10.xtop.mfet[delvto]"], -.025)

    def test_matched_cost(self):
        text = run.deck(next(c for c in run.cases() if c["name"] == "tt_matched"))[0]
        a = text.index(".subckt relay_tap")
        b = text.index(".ends", a) + len(".ends")
        sources = ["and.spice", "gasp/gasp.spice", "cells/dual.spice", "io/io.spice"]
        library = estimate.Library([(run.SURF / p).read_text() for p in sources] + [text[a:b]])
        cells, caps = estimate.inventory(text[:a]+text[b:], library)
        self.assertEqual(sum(len(fets)*count for (_, fets), count in cells.items()), 1334)
        area = estimate.pad_cost(caps["spine_pad"])["area_um2"]
        for (cell, fets), count in cells.items():
            if cell in ("inject", "gasp", "relay_tap", "drain"):
                area += count * estimate.folded(fets, estimate.RATES["median"])
        self.assertEqual(round(area, 4), 321.5584)

    def test_probe_failure(self):
        case = next(run.cases())
        report = dict(source=dict(words=[0, 1]), pins=dict(taps=["f0", "f1"]),
                      deck_args=case, edges={"clk":dict(rise_ps=[10], fall_ps=[20])})
        with self.assertRaisesRegex(ValueError, "expected 2"):
            run.timing(report, [], {})


class Connected(unittest.TestCase):
    def check_kernel(self, name):
        d = dot.design(name)
        saved = json.loads((run.HERE / f"{name}.json").read_text())
        self.assertEqual(saved["source"], d["source"])
        self.assertEqual(saved["pins"], d["pins"])
        self.assertEqual(saved["deck_sha256"], sha256(d["deck"].encode()).hexdigest())
        for lib in d["libs"]:
            path = run.SURF / lib
            self.assertEqual(saved["includes_sha256"][path.name], sha256(path.read_bytes()).hexdigest())
        phase = json.loads((run.HERE / f"{name}_phase.json").read_text())
        self.assertEqual(phase["phase"], dot.corners.compare(phase, saved))
        period = d["source"]["period_ps"]
        self.assertEqual(period, 1000)
        self.assertEqual([row["word"] for row in saved["q"]],
                         [dot.run.graph.reference(name, w) for w in d["source"]["words"]])
        self.assertEqual(saved["edges"]["clk"]["rise_ps"],
                         [d["source"]["rise_ps"] + i*period for i in range(len(saved["q"]))])
        for root, sample in zip(saved["edges"]["clk"]["rise_ps"], saved["q"], strict=True):
            self.assertEqual(sample["time_ps"], root + 2*period)
            lo, hi = sample["stable_ps"]
            self.assertLess(lo, sample["time_ps"])
            self.assertLess(sample["time_ps"], hi)
        for row in saved["overlap"]:
            self.assertGreater(row["old_gates_high"], 0)
            self.assertGreater(row["before_first_old_output_ps"], 0)
        for taps in d["pins"]["spines"]:
            last = saved["edges"]["clk"]["rise_ps"]
            for tap in taps:
                edges = saved["edges"][tap]
                for prev, a, b, v in zip(last, edges["rise_ps"], edges["fall_ps"],
                                         edges["peak_v"], strict=True):
                    self.assertLess(prev, a)
                    self.assertLess(a, b)
                    self.assertGreater(v, .9*d["supply_v"])
                last = edges["rise_ps"]
        return saved

    def test_dot(self):
        self.check_kernel("dot4")
        phase = json.loads((run.HERE / "dot4_phase.json").read_text())
        self.assertEqual(phase["phase"][0]["before"], 27)

    def test_tile(self):
        tile = self.check_kernel("tile")
        clocked = json.loads((run.SURF / "tile/v1b/tile.json").read_text())
        for key in ("source", "pins", "supply_v", "temperature_c", "step_ps"):
            self.assertEqual(tile[key], clocked[key])
        self.assertEqual([q["word"] for q in tile["q"]], [q["word"] for q in clocked["q"]])
        self.assertEqual(tile["source"]["stop_ps"], 7600)
        self.assertAlmostEqual(tile["supply_energy_pj"]/clocked["supply_energy_pj"], .97962, 5)
        for archive, lead in ((tile, 192.5), (clocked, 297.5)):
            self.assertEqual(min(q["time_ps"]-q["stable_ps"][0] for q in archive["q"]), lead)
        self.assertEqual(min(row["old_arithmetic_high"] for row in tile["overlap"]), 20)
        self.assertEqual(len(tile["handshake"]), 4)
        for k, row in enumerate(tile["handshake"]):
            self.assertEqual(row["taps"], 17)
            self.assertGreater(row["low_gap_ps"], 0)
            self.assertGreater(row["earliest_refill_ps"], 0)
            previous = tile["edges"]["clk"]["rise_ps"]
            for j in range(18):
                link = row["links"][f"b{k}_p{j}"]
                for start, end, before, peak in zip(link["rise_ps"], link["fall_ps"],
                                                     previous, link["peak_v"], strict=True):
                    self.assertLess(before, start)
                    self.assertLess(start, end)
                    self.assertGreater(peak, .9*tile["supply_v"])
                previous = link["rise_ps"]

    def test_tile_cost(self):
        for deck, count_mos, area in ((dot.design("tile"), 59088, 2182.0928),
                                (dot.run.variant("tile", "v1b"), 58728, 1861.7856)):
            files = ["and.spice", *deck["libs"]]
            lib = estimate.Library((run.SURF / p).read_text() for p in files)
            cells, _ = estimate.inventory(deck["deck"], lib)
            self.assertEqual(sum(count*len(devices) for (_, devices), count in cells.items()), count_mos)
            timing = {"inject", "gasp", "drain", "spine_inv", "surf_tap"}
            folded = sum(count*estimate.folded(devices, estimate.RATES["median"])
                         for (cell, devices), count in cells.items() if cell in timing)
            self.assertEqual(round(folded, 4), area)


class Adder(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.saved = json.loads((run.HERE / "results.json").read_text())
        cls.rows = {r["case"]["name"]: r for r in cls.saved["runs"]}

    def test_inputs(self):
        for key, digest in self.saved["source_sha256"].items():
            self.assertEqual(digest, sha256((run.SURF / key).read_bytes()).hexdigest(), key)
        self.assertEqual(self.saved["model_revision"], run.sweep.REV)
        self.assertEqual(len(self.saved["runs"]), len(self.rows))
        self.assertEqual([r["case"] for r in self.saved["runs"]], list(run.cases()))
        for case in run.cases():
            row = self.rows[case["name"]]
            run.check_outcome(row)
            body, stop, values = run.deck(case)
            self.assertEqual(row["deck_sha256"], sha256(body.encode()).hexdigest())
            self.assertEqual(row["altered"], len(values))
            self.assertEqual(len(row["samples_sha256"]), 64)
            self.assertIn(f"p {stop}p 0 ", body)
            if case.get("assisted", True):
                self.assertEqual(body.count("Vclk clk 0 PWL"), 1)
                self.assertNotRegex(body, r"\nV\w+ f[p0-9]")
                if "tap_options" in case:
                    self.assertEqual(body.count(" vdd surf_tap "), 11)
                    self.assertNotIn(" vdd inject", body)
                else:
                    self.assertEqual(body.count(" vdd inject\n"), 1)
                    small = 10 if case.get("matched") else 0
                    self.assertEqual(body.count(" vdd relay_tap\n"), small)
                    self.assertEqual(body.count(" vdd gasp\n"), 10 + int(case.get("boundary", False))-small)
                    self.assertNotIn("surf_tap", body)

    def test_handshakes(self):
        for name, row in self.rows.items():
            if "timing" not in row:
                continue
            info = row["timing"]
            case = row["case"]
            count = len(case["words"])
            rise, fall = row["state_rises_ps"], row["state_falls_ps"]
            self.assertEqual(len(rise), info["taps"]+1)
            self.assertEqual(len(fall), len(rise))
            prev = [500+i*case["period"] for i in range(count)]
            for j, (a, b) in enumerate(zip(rise, fall, strict=True)):
                self.assertEqual(len(a), count, name)
                for old, start, end in zip(prev, a, b, strict=True):
                    self.assertLess(old, start, name)
                    self.assertLess(start, end, name)
                for end, following in zip(b[:-1], a[1:], strict=True):
                    self.assertLess(end, following, name)
                prev = a
            ack = [end-start for old, new in zip(fall, rise[1:])
                   for end, start in zip(old, new, strict=True)]
            self.assertEqual(info["ack_after_fill_ps"], [round(min(ack), 3), round(max(ack), 3)])
            margins = [start-end for old, new in zip(rise, fall[1:])
                       for start, end in zip(old[1:], new[:-1], strict=True)]
            self.assertEqual(info["earliest_refill_ps"], round(min(margins), 3))
            taps = row["tap_rises_ps"]
            self.assertEqual(len(taps), info["taps"])
            hops = [b-a for old, new in zip(taps, taps[1:]) for a,b in zip(old, new, strict=True)]
            self.assertGreater(min(hops), 0)
            self.assertEqual(info["hop_ps"], [round(min(hops), 3), round(max(hops), 3)])

    def test_stored_results(self):
        for name, row in self.rows.items():
            case = row["case"]
            if not case.get("boundary") or "failure" in row:
                continue
            period = case["period"]
            vdd = run.add2.PVT[case["corner"]][0]
            result = row["adder"]
            expected = [(w & 3) + (w >> 2) for w in case["words"]]
            self.assertEqual(result["output_words"], expected, name)
            self.assertEqual(result["q_sample_ps"], 2*period)
            self.assertEqual(result["q_guard_ps"], 20)
            self.assertGreaterEqual(result["q_min_swing_v"], .9*vdd)
            self.assertEqual([e["word"] for e in row["output_events"]], expected)
            for j, (read, word) in enumerate(zip(row["q_reads"], expected, strict=True)):
                at = 500 + (j+2)*period
                self.assertEqual(read["read_ps"], at)
                self.assertEqual(read["word"], word)
                self.assertLessEqual(read["stable_ps"][0], at-20)
                self.assertGreaterEqual(read["stable_ps"][1], at+20)
            # Observe the stored voltage on both sides of each scheduled read.
            for bit in range(3):
                q = row["q_edges"][f"q{bit}"]
                edges = sorted((stamp, int(key == "rise_ps"))
                               for key, stamps in q.items() for stamp in stamps)
                state = 0
                for j, word in enumerate(expected):
                    wanted = (word >> bit) & 1
                    target = 500 + (j+2)*period
                    if wanted != state:
                        stamp, state = edges.pop(0)
                        self.assertEqual(wanted, state)
                        self.assertLess(row["output_events"][j]["rise_ps"][bit], stamp)
                        self.assertLess(stamp, target-20)
                    if edges:
                        self.assertGreater(edges[0][0], target+20)
                self.assertFalse(edges)

    def test_backpressure(self):
        ready, held, lost = [self.rows[f"tt_release_{n}"] for n in [100, 2320, 3950]]
        self.assertGreater(ready["timing"]["earliest_refill_ps"], 0)
        self.assertLess(held["timing"]["earliest_refill_ps"], -300)
        self.assertGreater(held["timing"]["hop_ps"][1], 400)
        self.assertGreater(held["tap_rises_ps"][-1][1], held["state_falls_ps"][-1][0])
        self.assertEqual(ready["adder"]["output_words"], held["adder"]["output_words"])
        self.assertIn("fp8 has 4 pulses", lost["failure"])
        self.assertEqual(len(lost["state_rises_ps"][-1]), 2)
        self.assertEqual([s["word"] for s in lost["q_reads"]], ready["adder"]["output_words"])

    def test_energy_controls(self):
        for corner in run.SETTINGS:
            for mv in (-25, 0, 25):
                a, b = (self.rows[f"{corner}_{kind}_{mv}"] for kind in ("matched", "clocked"))
                self.assertEqual(a["stop_ps"], b["stop_ps"])
                for field in ("period", "words", "extra", "step", "mv"):
                    self.assertEqual(a["case"][field], b["case"][field])
                for row, count in ((a, 213), (b, 232)):
                    self.assertGreater(row["supply_energy_pj"], 0)
                    self.assertEqual(row["altered"], count if mv else 0)
                    self.assertEqual(len(row["q_reads"]), 5)

    def test_later_reads(self):
        for name, row in self.rows.items():
            c = row["case"]
            if not (c.get("energy") or c.get("matched") and c.get("boundary")):
                continue
            self.assertTrue("adder" in row or row["failure"].startswith(("q", "f0: runt")), name)
            period = c["period"]
            for j, (word, observed, plateau) in enumerate(zip(
                    c["words"], row["q_later"], row["q_intervals_ps"], strict=True)):
                at = 500 + (j+2.25)*period
                self.assertEqual(observed["read_ps"], at)
                self.assertEqual(observed["word"], (word & 3) + (word >> 2), name)
                self.assertLessEqual(observed["stable_ps"][0], at - 20)
                self.assertGreaterEqual(observed["stable_ps"][1], at + 20)
                self.assertLessEqual(plateau[0], 2.25*period - 20)
                self.assertGreaterEqual(plateau[1], 2.25*period + 20)

    def test_capture(self):
        windows = self.saved["capture"]
        self.assertEqual(windows, run.apertures(self.saved["runs"]))
        for name, window in windows.items():
            read = window["read_ps"]
            lower, upper = window["guarded_ps"]
            self.assertLess(lower, upper, name)
            for trial in window["names"]:
                row = self.rows[trial]
                outputs = row["output_events"]
                inputs = row["case"]["words"]
                self.assertEqual([event["word"] for event in outputs],
                                 [(w & 3)+(w >> 2) for w in inputs])
                for (start, end), out in zip(row["q_intervals_ps"], outputs, strict=True):
                    self.assertLessEqual(start, lower-20, trial)
                    self.assertGreaterEqual(end, upper+20, trial)
                    if "failure" not in row:
                        self.assertLessEqual(start, read-20, trial)
                        self.assertGreaterEqual(end, read+20, trial)
            if lower <= read <= upper:
                self.assertFalse(any(self.rows[t].get("failure", "").startswith("q")
                                     for t in window["names"]))
        self.assertGreater(windows["tt_matched"]["guarded_ps"][0], 1100)
        self.assertLess(windows["tt_clocked"]["guarded_ps"][0], 1100)
        fine = self.rows["tt_guard_fine"]
        self.assertEqual(fine["bad_samples"][0]["at_ps"], 2130)
        self.assertLess(fine["bad_samples"][0]["v"], 1.62)
        self.assertEqual([sample["word"] for sample in fine["q_reads"]], [0, 6, 1, 2, 3])

    def test_runt(self):
        for name in ("ss_clocked_25", "ss_peak_fine"):
            row = self.rows[name]
            self.assertIn("f0: runt", row["failure"])
            self.assertLess(max(row["tap_peaks_v"][0]), .9 * run.add2.PVT["ss"][0])
            self.assertEqual([sample["word"] for sample in row["q_reads"]], [0, 6, 1, 2, 3])

    def test_phase_pair(self):
        for tag, (period, _, delta, _, _) in run.SETTINGS.items():
            for pair, control in (("pair", "off"), ("matched_pair", "light_off")):
                on, off = [self.rows[f"{tag}_{trial}"] for trial in (pair, control)]
                self.assertEqual(on["case"]["extra"], off["case"]["extra"])
                for record in (on, off):
                    if "adder" in record:
                        data = record["adder"]
                        a, b = data["pair_rise_ps"]
                        spread = [round(abs(y-x-period), 4) for x, y in zip(a, b, strict=True)]
                        self.assertEqual(data["spread_ps"], spread)
                        self.assertEqual(data["output_words"], [4]*4)
                    else:
                        # A runt upstream disqualifies a trial even when every
                        # result rail crosses half supply in the right order.
                        self.assertIn("runt", record["failure"])
                        traces = {"edges": record["outputs"]}
                        rails = [run.add2.events(traces, run.add2.rails(key))
                                 for key in run.add2.OUTPUTS]
                        spread = [abs(edges[2][0]-edges[1][0]-period) for edges in rails]
                    if record is on:
                        self.assertLess(max(spread), 2*delta)
                    else:
                        self.assertGreater(min(spread), 1.9*delta)
