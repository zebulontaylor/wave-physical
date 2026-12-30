"""Replay the dot, offset assignments, bit-7 overlap and storage checks offline."""

import json
import sys
import unittest
from collections import Counter
from hashlib import sha256
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.lean_tracking import design, run, sign, witness


def report(period):
    return json.loads((design.HERE / f"tt{period}.json").read_bytes())


def signature(text):
    return sha256(text.encode()).hexdigest()


class TrackingTest(unittest.TestCase):
    def test_polarity(self):
        r = report(480)
        s = r["sign"]
        self.assertEqual(s["deck_sha256"], signature(sign.fixture()[0]))
        for key, digest in s["includes_sha256"].items():
            self.assertEqual(digest, r["trials"]["nominal"]["includes_sha256"][key])
        delays = s["results"]
        for group, edge in (("p", "rise_ps"), ("n", "fall_ps")):
            for i in range(2):
                fast, slow = delays[group + "fast"][edge][i], delays[group + "slow"][edge][i]
                self.assertLess(fast, delays["base"][edge][i])
                self.assertGreater(slow, delays["base"][edge][i])

    def test_circuit(self):
        nominal = design.nominal()
        self.assertEqual(len(nominal["graph"]["nodes"]), 246)
        self.assertEqual(
            run.populations(nominal),
            {
                "logic": {"n": 2252, "p": 844},
                "relay": {"n": 372, "p": 248},
                "timing": {"n": 127, "p": 127},
            },
        )
        hardware = [x for x in nominal["deck"].splitlines() if x.startswith(("X", "C", "R"))]
        for period, cases in run.PERIOD_CASES.items():
            data = report(period)
            reference = design.nominal(period)["deck"]
            self.assertEqual(data["inventory"], design.connected.inventory(reference))
            self.assertEqual(
                hardware, [x for x in reference.splitlines() if x.startswith(("X", "C", "R"))]
            )
            self.assertEqual(tuple(data["trials"]), cases)
            for key in cases:
                with self.subTest(case=key, period=period):
                    d, shifts = design.design(key, period)
                    r = data["trials"][key]
                    self.assertEqual(d["source"], data["source"])
                    self.assertEqual(data["data_offset_ps"], 70)
                    self.assertEqual(1500, r["read_ps"])
                    self.assertEqual(
                        design.connected.fused.graph_hash(d["graph"]), r["graph_sha256"]
                    )
                    for name, text in design.connected.files(d, design.PROFILE).items():
                        known = r["deck_sha256"] if name == "run.sp" else r["includes_sha256"][name]
                        self.assertEqual(signature(text), known)
                    without = "".join(
                        line
                        for line in d["deck"].splitlines(keepends=True)
                        if not line.startswith(("alter ", "print "))
                    )
                    self.assertEqual(without, reference)
                    self.assertEqual(r["verified_count"], 3970 if key != "nominal" else 0)
                    self.assertEqual(run.digest(shifts), r["verified_sha256"])
                    self.assertEqual(
                        r["verified_by_mv"], Counter(str(round(x * 1000)) for x in shifts.values())
                    )
                    self.assertFalse(any("xtx" in pin or "xrx" in pin for pin in shifts))
                    for kind, fets in design.transistors(d).items():
                        delta = r["timing_mv" if kind == "timing" else "data_mv"]
                        for pin, polarity in fets.items():
                            self.assertEqual(shifts.get(pin, 0), delta * polarity / 1000)

    def test_carry(self):
        for period in run.PERIOD_CASES:
            data = report(period)
            for case, r in data["trials"].items():
                with self.subTest(case=case, period=period):
                    edges = r["edges"]
                    root = edges["clk"]["rise_ps"][1]
                    inputs = [run.events((f"t{i}", f"n{i}"), edges)[1] for i in (290, 291, 288)]
                    self.assertEqual([e[2] for e in inputs], [1, 1, 1])
                    enable = max(t for t, w, v in inputs)
                    end = min(t + w for t, w, v in inputs)
                    start, fall = [edges["f301"][k][1] for k in ("rise_ps", "fall_ps")]
                    late = r["carry"][-1]
                    self.assertEqual(late["pin"], 301)
                    timing = late["ps"]
                    self.assertEqual(round(enable - root, 3), timing["enable"])
                    self.assertEqual(round(start - root, 3), timing["fast_rise"])
                    self.assertEqual(round(fall - root, 3), timing["fast_fall"])
                    overlap = round(min(fall, end) - max(start, enable), 3)
                    self.assertEqual(overlap, timing["with_fast"])
                    pulses = run.events(("t301", "n301"), edges)
                    live = [
                        (rise, w)
                        for rise, w, bit in pulses
                        if bit and enable < rise < enable + period / 2
                    ]
                    self.assertEqual(bool(live), "rise" in timing)
                    if live:
                        self.assertEqual(live, [(round(timing["rise"] + root, 3), timing["width"])])

    def test_stored_words(self):
        for period in run.PERIOD_CASES:
            data = report(period)
            d = design.nominal(period)
            target = [design.graph.reference("dot4", w) for w in d["source"]["words"]]
            self.assertEqual(target, [0, 900, 123, 504, 519, 519])
            for key, r in data["trials"].items():
                with self.subTest(case=key, period=period):
                    self.assertTrue(r["launch_guard_passed"])
                    for group, count in (("root", 6), ("taps", 72), ("leaves", 1668)):
                        self.assertEqual(count, r["clock_pulses"][group]["pulses"])
                        self.assertGreater(r["clock_pulses"][group]["low_10_ps"][0], 0)
                    weak = r["timing_minimum"]
                    self.assertEqual(weak["peak_v"], min(weak["crossings"]["peak_v"]))
                    self.assertEqual(
                        r["clock_pulses"]["leaves"].get("runts", 0), weak["below_target"]
                    )
                    if not r["accepted"]:
                        self.assertIn("failure", r)
                        continue
                    self.assertFalse(r["pulses"]["wrong_sequences"])
                    self.assertFalse(r["pulses"]["runts"])
                    self.assertFalse(r["data_gaps"]["missed_reset"])
                    self.assertGreaterEqual(min(r["guard_ps"]), 20)
                    self.assertEqual([q["word"] for q in r["q"]], target)
                    for bit, pair in enumerate(d["pins"]["outputs"]):
                        pulses = run.events(pair, r["edges"])
                        self.assertEqual([p[2] for p in pulses], [x >> bit & 1 for x in target])
                    for q in r["q"]:
                        for bit, pin in enumerate(d["pins"]["q"]):
                            for marks in r["q_thresholds"][pin].values():
                                for dt in (-20, 0, 20):
                                    stamp = q["time_ps"] + dt
                                    actual = sum(t < stamp for t in marks["rise_ps"]) - sum(
                                        t < stamp for t in marks["fall_ps"]
                                    )
                                    self.assertEqual(actual, q["word"] >> bit & 1)

    def test_assist_and_reset_limits(self):
        all_cases = {p: report(p)["trials"] for p in run.PERIOD_CASES}
        for period, cases in all_cases.items():
            for name, r in cases.items():
                passed = period == 480 or (period == 460 and name != "fast_data")
                self.assertEqual(r["at_1520"]["accepted"], passed)
                if passed:
                    control = next(x for x in r["read_controls"] if x["delay_ps"] == 1520)
                    self.assertTrue(control["guarded"])
                    self.assertEqual(control["guard_ps"], r["at_1520"]["guard_ps"])
        windows = [x["q_aperture"]["raw_read_ps"] for x in all_cases[480].values()]
        self.assertEqual(run.window(windows), report(480)["shared_read"])
        self.assertEqual(run.window(windows)["guarded_ps"], [1497.5, 1527.5])
        short = all_cases[440]
        self.assertEqual(short["nominal"]["timing_minimum"]["below_target"], 8)
        self.assertEqual(short["slow_data"]["timing_minimum"]["below_target"], 0)
        self.assertEqual(len(short["slow_data"]["pulses"]["runts"]), 3)
        self.assertLess(short["slow_data"]["carry"][-1]["peak_v"], 0.9)
        self.assertEqual(short["fast_data"]["data_gaps"]["missed_reset"], {"sbuf": 7})
        self.assertEqual(short["fast_data"]["timing_minimum"]["below_target"], 368)
        actual = run.events(("t309", "n309"), short["fast_data"]["edges"])
        self.assertEqual([p[2] for p in actual], [0, 1, 0, 1])
        self.assertGreater(actual[0][1], 440)
        self.assertGreater(actual[-1][1], 440)
        medium = all_cases[460]
        self.assertFalse(medium["slow_data"]["accepted"])
        self.assertEqual(medium["slow_data"]["failure"]["kind"], "guard")
        self.assertEqual(medium["fast_data"]["data_gaps"]["missed_reset"], {"sbuf": 5})

    def test_projected_burst(self):
        for period in (440, 460, 480):
            r = json.loads((design.HERE / f"witness{period}.json").read_bytes())
            d = witness.circuit(period)
            self.assertEqual(d["source"], r["source"])
            self.assertEqual(signature(d["deck"]), r["deck_sha256"])
            self.assertEqual(d["graph"], design.nominal(period)["graph"])
            words = [design.graph.reference("dot4", x) for x in d["source"]["words"]]
            self.assertEqual(words, [448, 154, 256, 187, 20, 150, 67, 58])
            self.assertEqual(r["tx4"]["includes_sha256"], r["includes_sha256"])
            dot = witness.characterize(
                r["response"]["inputs_ps"],
                r["response"]["assist_ps"],
                r["edges"]["t308"],
                r["q_thresholds"]["q8"],
                period,
            )
            self.assertEqual(dot, r["response"])
            full = r["tx4"]
            original = witness.characterize(
                full["response"]["inputs_ps"],
                full["response"]["assist_ps"],
                full["output"],
                full["q"],
                period,
            )
            self.assertEqual(original, full["response"])
            self.assertLess(abs(dot["assist_ps"][1] - original["assist_ps"][1]), 1)
            if period == 440:
                self.assertGreater(original["all_ready_ps"] - dot["all_ready_ps"], 35)
                self.assertLess(original["peak_v"], 1.62)
                self.assertIsNone(original["q_rise_90_ps"])
                self.assertGreater(dot["peak_v"], 1.62)
            if period == 460:
                self.assertGreater(original["peak_v"], 1.62)
                self.assertGreater(original["q_rise_90_ps"], 1500)
                self.assertEqual(r["data_gaps"]["missed_reset"], {"sbuf": 5})
                self.assertEqual(full["missed_reset"], {"sbuf": 17})
            if period == 480:
                self.assertEqual(r["data_gaps"]["missed_reset"], {"sbuf": 3})
                self.assertFalse(full["missed_reset"])
                self.assertEqual(full["q_aperture"]["guarded_read_ps"], [1515.0, 1567.5])
                # A shorter interval above half supply leaves the TX4 relay
                # more time to return its two outputs below 10%.
                pulses = run.events(("t302", "n302"), r["edges"])
                pair = full["relay1206_ps"]
                self.assertEqual(round(pulses[-1][0] - sum(pulses[-2][:2]), 3), 80.447)
                self.assertEqual(round(period + pair[-1][0] - pair[-2][1], 3), 92.163)


if __name__ == "__main__":
    unittest.main()
