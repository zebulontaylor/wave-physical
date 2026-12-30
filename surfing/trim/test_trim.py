"""Check that changing inverter width preserves the rest of the circuit."""

from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.lean import connected
from surfing.trim.chain import apply_trim
from surfing.trim.run import aperture, HERE, KIND, SETTINGS, PROFILE


class TrimTest(unittest.TestCase):
    def test_only_post_launch_pairs_change(self):
        for kind, count in (("dot4_cut2", 1), ("cut2", 4)):
            d = connected.circuit(kind, 480)
            original = d["deck"]
            self.assertEqual(apply_trim(d, "w1.15"), d)
            resized = apply_trim(d, "w0.85")
            self.assertEqual(d["deck"], original)
            self.assertEqual(resized["wn"], .85)
            diffs = [(a, b) for a, b in zip(original.splitlines(),
                                             resized["deck"].splitlines(), strict=True) if a != b]
            self.assertEqual(len(diffs), count*24)
            expected = {f"Xb{k}_{name}" for k in range(count) for i in range(2, 14)
                        for name in (f"neg{i}", f"clk{i+1}")}
            self.assertEqual({a.split()[0] for a, b in diffs}, expected)
            for a, b in diffs:
                self.assertEqual(a.replace("wn=1.15", "wn=0.85"), b)

    def test_changed_chain_rejected(self):
        d = connected.circuit("dot4_cut2", 480)
        with self.assertRaises(ValueError):
            apply_trim(dict(d, deck=d["deck"].replace("Xb0_neg2", "Xother")), "w0.85")

    def test_saved_measurements_match_decks(self):
        for path in (HERE/"traces").glob("*.json"):
            with self.subTest(path=path.name):
                row = json.loads(path.read_text())
                period, offset = SETTINGS[row["corner"]]
                d = connected.circuit(KIND, period, row["corner"])
                d = apply_trim(connected.design.drive(d, offset), row["code"])
                for name, text in connected.files(d, PROFILE).items():
                    saved = row["deck_sha256"] if name == "run.sp" else row["includes_sha256"][name]
                    self.assertEqual(saved, sha256(text.encode()).hexdigest(), name)
                self.assertEqual(row["source"], d["source"])
                self.assertGreater(row["clocks"]["leaves"]["low_10_ps"][0], 0)
                self.assertEqual(row["accepted"], row["pulses_passed"] and
                                 row["q"]["q_passed"] and row["launch_guard_passed"])

    def test_width_tradeoff(self):
        def trace(case):
            return json.loads((HERE/"traces"/f"full_{case}.json").read_text())

        early, late = trace("ss_w1.15"), trace("ss_w0.95")
        self.assertEqual(early["failure"]["nodes"], ["t301", "n301"])
        self.assertTrue(late["accepted"])
        for edge in ("rise_ps", "fall_ps"):
            self.assertLess(early["assist_from_root_ps"]["f301"][edge][1],
                            late["assist_from_root_ps"]["f301"][edge][1])
        reset = trace("ff_w0.85")
        self.assertTrue(reset["q"]["q_passed"])
        self.assertFalse(reset["accepted"])
        self.assertEqual(reset["missed_reset"], {"sbuf": 1})
        self.assertEqual(reset["worst_reset"]["gate"], 302)
        self.assertTrue(trace("ff_w0.95")["accepted"])
        self.assertTrue(trace("tt_w0.95")["accepted"])

    def test_equal_footprint(self):
        paths = [("results", "inv"), ("taper", "inv_115")]
        for name, cell in paths:
            layout = json.loads((HERE.parent/"layout"/f"{name}.json").read_text())
            self.assertEqual(layout["cells"][cell]["area_um2"], 10.0096)
            self.assertEqual(layout["cells"][cell]["drawn_fets"], 2)

    def test_center_uses_both_words(self):
        d = dict(name="fa", supply_v=1, source=dict(words=[0, 1], period_ps=100),
                 pins=dict(q=["q"], outputs=[["t", "n"]]))
        t = list(range(400))
        v = {"clk": [int(i in range(10, 30) or i in range(110, 130)) for i in t],
             "n": [int(70 <= i < 90) for i in t], "t": [int(170 <= i < 190) for i in t],
             "q": [int(i >= 200) for i in t]}
        # Q is low through 199 ps and high from 200 ps. Relative to
        # the 9.5 and 109.5 ps roots, the common interval is 90.5–189.5 ps.
        q = aperture(d, t, v)
        self.assertEqual(q["center_ps"], 140)
        self.assertEqual(q["guarded_read_ps"], [110.5, 169.5])


if __name__ == "__main__":
    unittest.main()
