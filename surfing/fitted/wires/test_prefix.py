"""Cross-check the recorded prefix without a build tree or a new transient."""

from hashlib import sha256
import json
import unittest

import prefix


REPORT = json.loads((prefix.HERE / "results.json").read_text())


class PrefixTest(unittest.TestCase):
    def test_overlap(self):
        a = dict(rise=3, fall=10)
        self.assertEqual(prefix.overlap(a, dict(rise=4, fall=7)), 3)
        self.assertEqual(prefix.overlap(a, dict(rise=12, fall=25)), -2)

    def test_measurements(self):
        source = prefix.SURF / "extracted/evidence/first_products.json"
        check = json.loads(source.read_text())
        self.assertEqual(check["products"], REPORT["products"])
        self.assertEqual(REPORT["next_pairs"], len(prefix.PRODUCTS))
        self.assertEqual(set(check["weak"]), {f"n{row['id']}" for row in REPORT["weak"]})
        for row in REPORT["weak"]:
            witness = check["weak"][f"n{row['id']}"]
            self.assertAlmostEqual(row["overlap_ps"], witness["overlap_ps"], delta=0.002)
            self.assertAlmostEqual(row["peak_v"], witness["output"]["peak_v"], delta=0.0001)
            skew = abs(witness["af"]["rise_ps"][0] - witness["bf"]["rise_ps"][0])
            self.assertAlmostEqual(sum(row["skew_ps"]), skew, delta=0.004)
            self.assertEqual(
                {tuple(row["early"]), tuple(row["late"])},
                {prefix.branch(row["id"], pin) for pin in (0, 1)},
            )

    def test_guard(self):
        table = json.loads((prefix.SURF / "fitted/tt.json").read_text())
        guards = [row["min_overlap_ps"] for row in table["cells"] if row["op"] == "sand"]
        self.assertEqual(max(guards), prefix.GUARD)

    def test_holdout(self):
        test = {
            i
            for i in prefix.PRODUCTS
            if all(prefix.branch(i, p)[0] in (*range(16, 32), *range(48, 64)) for p in (0, 1))
        }
        weak = {row["id"] for row in REPORT["weak"]} & test
        for name in ("live", "equal_branches", "spines_boost"):
            score = REPORT["fit"][name]
            self.assertEqual(len(test), score["joins"])
            self.assertEqual(weak, set(score["caught"] + score["missed"]))
            self.assertLessEqual(set(score["false_alarms"]), test - weak)

    def test_tree_records(self):
        for name, summary in (("spines_boost", REPORT["fit"]), ("local_spines_boost_taper", REPORT)):
            tree = (prefix.SURF / f"tree/{name}.json").read_bytes()
            self.assertEqual(sha256(tree).hexdigest(), summary[name]["sha256"])
