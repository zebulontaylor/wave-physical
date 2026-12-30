"""Check compact graph transformations and replay the archived electrical results."""

from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact import design, launch, pilot, verify
from surfing.compact.run import CASES


class CompactTest(unittest.TestCase):
    def test_area_and_timing_use_same_circuit(self):
        folder = design.HERE.parent / "area"
        for name in ("compact", "dense"):
            designs = json.loads((folder / f"{name}.json").read_bytes())["designs"]
            keys = ("fused", "pruned", "pruned_psbuf") if name == "compact" else ("cut2", "cut2_psbuf")
            for kind in keys:
                row = designs[kind]
                d = design.circuit(kind, 480)
                self.assertEqual(design.run.graph_hash(d["graph"]), row["graph_sha256"])
                expected = row["connected_decks_sha256"]["tt_480ps"] if name == "compact" else row["deck_sha256"]
                self.assertEqual(sha256(d["deck"].encode()).hexdigest(), expected)
                self.assertEqual(d["deck"].count(" vdd surf_tx4\n"), 64)
                self.assertEqual(d["deck"].count(" vdd surf_rx\n"), 40)

    def test_output_cut_preserves_arithmetic(self):
        full = design.circuit("fused", 480)["graph"]
        compact = design.circuit("cut2_psbuf", 480)["graph"]
        self.assertEqual(verify.arithmetic(full), verify.arithmetic(compact))
        levels = {n["id"]:n["level"] for n in compact["nodes"]}
        self.assertEqual([levels[x] for x in compact["outputs"]], ([9]*7+[10,11,11])*4)
        self.assertEqual(len(full["nodes"])-len(compact["nodes"]), 60)

    def test_source_phase(self):
        default = design.circuit("cut2", 480)
        late = design.drive(default, 70)
        pairs = zip(default["deck"].splitlines(), late["deck"].splitlines(), strict=True)
        changed = [a.split()[0] for a,b in pairs if a != b]
        self.assertEqual(changed, [f"Vd{i}" for i in range(64)])
        self.assertIn("735p 0.0 765p 1.8", late["deck"])
        self.assertEqual(design.drive(default, -96)["deck"], default["deck"])

    def test_connected(self):
        for name in CASES:
            with self.subTest(name=name):
                info = verify.verify(name)
                self.assertTrue(info["passed"])
                self.assertEqual(info["q_bits"], 240)
                self.assertEqual([t["passed"] for t in info["trials"]],
                                 [True] if info["period_ps"] == 720 else [False, False, True])
                self.assertGreater(min(info["min_q_before_ps"], info["min_q_after_ps"]), 20)

    def test_latch_constraints(self):
        record = json.loads((design.HERE / "pilot.json").read_bytes())
        path = design.HERE / "constraints.json"
        self.assertEqual(record["constraints_sha256"], sha256(path.read_bytes()).hexdigest())
        self.assertEqual(record["latch_spice_sha256"], launch.DIGEST)
        self.assertEqual(record["cases"].keys(), pilot.CASES.keys())
        for key, case in record["cases"].items():
            d = pilot.design(key)
            self.assertEqual(case["deck_sha256"], sha256(d["deck"].encode()).hexdigest())
            self.assertEqual(case["configuration"], d["frontend"])
            self.assertEqual(case["observed"]["pulses"], 384)
            self.assertEqual(case["passed"], key != "lp0")
            for k, v in launch.qualify(case["observed"]).items():
                self.assertEqual(case[k], v)


if __name__ == "__main__":
    unittest.main()
