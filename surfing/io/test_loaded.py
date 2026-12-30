"""Reject stale final-gate stimuli and lost pulses even when the latch holds."""

from hashlib import sha256
import json
import unittest

from surfing.io import loaded, witness
from surfing.io.boundary import HERE, edges


class GateTest(unittest.TestCase):
    def check_cases(self, name, cases, extra):
        data = json.loads((HERE / f"{name}.json").read_text())
        self.assertEqual(data["source_sha256"], loaded.hashes() | extra)
        self.assertEqual(data["revision"], loaded.sweep.REV)
        self.assertEqual(len(data["trials"]), 12)
        for case, row in zip(cases, data["trials"], strict=True):
            corner, node, layout, params, pins, bits, roots, samples, tag = case
            self.assertEqual(case[:3], tuple(row[k] for k in ("corner", "node", "layout")))
            self.assertEqual(case[5:], tuple(row[k] for k in ("bits", "roots", "samples", "tag")))
            self.assertEqual(
                row["deck_sha256"], sha256(loaded.deck(*case[:5]).encode()).hexdigest()
            )
            for n in loaded.inputs(node):
                t, y = zip(*pins[n])
                self.assertEqual(t[0], 0)
                self.assertEqual(t[-1], params["stop_ps"])
                self.assertTrue(all(a < b for a, b in zip(t, t[1:])))
            for label in ("base", "sense"):
                measured = row[label]
                self.assertEqual(len(bits), len(measured["expected_peaks_vdd"]))
                if "reject" not in measured:
                    self.assertEqual(measured["sampled"], bits)
                    self.assertEqual(len(measured["rails"]), len(bits))
                    for r in measured["changes"]:
                        self.assertGreater(r["setup_ps"], 0)
                        self.assertGreater(r["settle_ps"], r["contamination_ps"])
        return data["trials"]

    def test_dot(self):
        rows = self.check_cases("loaded", loaded.cases(), {})
        failed = [r for r in rows if r["corner"] == "ff" and r["node"] == 474]
        self.assertEqual(len(failed), 2)
        self.assertIn("reject", failed[0]["base"])

    def test_witness(self):
        data = json.loads(witness.INPUTS.read_text())
        self.assertEqual(len(data["cases"]), 3)
        for row in data["cases"]:
            for history in (True, False):
                node, params, pins, bits, roots, samples, tag = witness.generate(row, history)
                v = loaded.CORNERS[row["corner"]].v
                t, y = zip(*pins[f"f{node}"])
                transitions = edges(t, y, 0.5 * v)
                self.assertEqual(len(transitions), 2 * len(bits))
                for target, r, (a, _), (b, _) in zip(
                    row["frames"][::-1], roots[::-1], transitions[-2::-2], transitions[::-2]
                ):
                    self.assertAlmostEqual(a - r, target["fast"][0], delta=0.001)
                    self.assertAlmostEqual(b - a, target["fast"][1], delta=0.001)
                self.assertEqual(bits.count("1"), int(history))
        self.check_cases("witness", witness.cases(), witness.extras())

    def test_lost_repeat(self):
        # A second zero is missing. The final state alone looks correct.
        t = list(range(20))
        tr = {"bt": [0] * 20, "bf": [float(i == 7) for i in t], "bq": [0] * 20}
        result = loaded.measure(t, tr, "b", "00", [10, 15], [0, 5], 1)
        self.assertEqual(result["sampled"], "00")
        self.assertIn("count", result["reject"])

    def test_local_shift(self):
        from surfing.io import local

        data = json.loads((HERE / "local.json").read_text())
        source = (
            loaded.hashes()
            | witness.extras()
            | {"io/local.py": sha256((HERE / "local.py").read_bytes()).hexdigest()}
        )
        self.assertEqual(data["source_sha256"], source)
        cases = [c for c in witness.cases() if c[2]]
        self.assertEqual(len(data["trials"]), 6)
        for case, row in zip(cases, data["trials"], strict=True):
            text, shifts = local.deck(*case[:5])
            self.assertEqual(row["deck_sha256"], sha256(text.encode()).hexdigest())
            self.assertEqual(len(shifts), row["devices"])
            self.assertEqual(set(shifts.values()), {-0.025, 0.025})
            self.assertEqual(case[5:], tuple(row[k] for k in ("bits", "roots", "samples", "tag")))
            if row["corner"] == "ff":
                for label in ("base", "sense"):
                    self.assertIn("runt", row[label]["reject"])
                    self.assertLess(row[label]["expected_peaks_vdd"][1], 0.6)
            elif row["tag"] == "w1752_toggle":
                self.assertLess(row["base"]["changes"][1]["setup_ps"], 0)
                self.assertEqual(row["base"]["sampled_plus300"], "100")
                self.assertGreater(row["sense"]["changes"][1]["setup_ps"], 0)
                self.assertNotIn("reject", row["sense"])
            else:
                self.assertNotIn("reject", row["base"])
                self.assertNotIn("reject", row["sense"])
