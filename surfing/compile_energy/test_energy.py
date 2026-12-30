"""Check the fixed-read library search and the archived current partitions."""

from hashlib import sha256
import json
from math import ceil
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from surfing.compile.emit import design, evaluate, layout
from surfing.compile_energy.fixture import fixture
from surfing.compile_energy.profile import alternate
from surfing.compile_energy.search import footprint, search, select

HERE = Path(__file__).resolve().parent
BASE = HERE.parent/"compile/evidence/opt"
LOCAL = HERE/"evidence"
TX2 = HERE.parent/"compile_tx2/evidence/tt720_holdout.json"
VARIANTS = ("weak", "weak_add", "prior", "packed", "weak_dot")
WEAK = HERE.parent/"boost_power/weak.lef"


def read(path):
    return json.loads(path.read_text())


class Profile(unittest.TestCase):
    def test_power_veto(self):
        folded = read(BASE/"add8_wave_tt.json")
        weak = read(LOCAL/"weak_add_train.json")
        self.assertEqual(select([folded, weak]), 1)
        bad = dict(weak, errors={"driver": 1}, verdict="fail")
        self.assertEqual(select([folded, bad]), 0)
        self.assertIsNone(select([bad]))
        with self.assertRaises(ValueError):
            select([folded, dict(weak, source=dict(weak["source"], period_ps=900))])

    @patch("surfing.compile_energy.search.run")
    def test_no_holdout_reselection(self, run):
        baseline = read(BASE/"small_hd_wave_tt.json")
        train = read(LOCAL/"weak_train.json")
        held = read(LOCAL/"weak_test.json")
        run.side_effect = [baseline, train, dict(held, verdict="fail", errors={"q": 1})]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)/"comparison"
            self.assertFalse(search({}, [(0, 0), (1, 1)], [(2, 2), (3, 3)], [WEAK], out))
            self.assertEqual(read(out/"selection.json")["selected"], 1)
            self.assertEqual(run.call_count, 3)
            self.assertEqual(run.call_args.args[-1], train["read_ps"])

    def test_tx2_fixture(self):
        g, words = fixture()
        rows = [tuple(int(word, 16) for word in line.split()) for line in words.splitlines()]
        self.assertEqual([evaluate(g, x)[1] for x, _ in rows], [y for _, y in rows])
        d = layout(design(g, rows))
        self.assertEqual(sum(k == "surf_tx2" for k in d["physical_kinds"].values()), 8)
        weak = alternate(g, rows, WEAK)
        self.assertEqual(d["deck"].replace("folded.spice", "weak.spice"), weak["deck"])
        self.assertEqual(d["cell_files"]["narrow.spice"], weak["cell_files"]["narrow.spice"])
        sha = sha256(weak["cell_files"]["weak.spice"].encode()).hexdigest()
        self.assertEqual(read(LOCAL/"weak_test.json")["includes_sha256"]["weak.spice"], sha)

    def test_passed_pairs(self):
        for key in VARIANTS:
            train, test = [read(LOCAL/f"{key}_{role}.json") for role in ("train", "test")]
            self.assertTrue(set(train["source"]["words"]).isdisjoint(test["source"]["words"]))
            self.assertFalse(train["q"]["fixed"])
            self.assertTrue(test["q"]["fixed"])
            for attr in ("graph_sha256", "includes_sha256", "read_ps", "profile", "cells"):
                self.assertEqual(train[attr], test[attr])
            for run in (train, test):
                self.assertEqual(run["verdict"], "pass")
                self.assertFalse(run["errors"])
                self.assertGreaterEqual(min(run["q"]["margin_ps"]), 20)
                self.assertEqual([int(s["high"], 16) for s in run["q"]["samples"]], run["expected"])
            if key.startswith("weak"):
                ref = read(TX2 if key == "weak_dot" else BASE/f"{test['name']}_tt_holdout.json")
                for attr in ("source", "expected", "graph_sha256", "cells"):
                    self.assertEqual(test[attr], ref[attr])
                self.assertLess(test["energy_pj"], ref["energy_pj"])
                self.assertLessEqual(footprint(test, WEAK), footprint(ref, None))

    def test_weak_holdouts(self):
        for case in ("weak_parity", "weak_hd_base"):
            a, b = [read(LOCAL/f"{case}_{role}.json") for role in ("train", "test")]
            self.assertTrue(set(a["source"]["words"]).isdisjoint(b["source"]["words"]))
            for field in ("read_ps", "graph_sha256", "includes_sha256", "cells"):
                self.assertEqual(a[field], b[field])
            self.assertFalse(a["q"]["fixed"])
            self.assertTrue(b["q"]["fixed"])
            for row in (a, b):
                self.assertEqual(row["profile"], "weak")
                self.assertFalse(row["errors"])
                self.assertEqual(row["verdict"], "pass")

    def test_intervals(self):
        paths = [BASE/f"{name}_wave_tt_holdout.json" for name in ("small_hd", "add8")]
        paths.append(TX2)
        paths.extend(LOCAL/f"{key}_test.json" for key in VARIANTS)
        reports = {r["samples_sha256"]: r for r in map(read, paths)}
        for item in read(LOCAL/"intervals.json"):
            r = reports.pop(item["samples_sha256"])
            start = ceil(r["read_ps"]/r["source"]["period_ps"])
            cycles = item["cycles_pj"]
            self.assertEqual(len(cycles), len(r["source"]["words"]))
            self.assertAlmostEqual(item["before_pj"]+sum(cycles)+item["tail_pj"],
                                   r["energy_pj"], delta=.000005)
            self.assertEqual(item["occupied_start"], start)
            self.assertEqual(item["occupied_pj"], round(sum(cycles[start:])/(len(cycles)-start), 6))
        self.assertFalse(reports)


if __name__ == "__main__":
    unittest.main()
