"""Verify the fanout bench, its stimuli and the saved launch measurements."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import unittest

from surfing.io import fanout

HERE = Path(__file__).resolve().parent


class LaunchTest(unittest.TestCase):
    def study(self, name):
        results = json.loads((HERE / f"{name}.json").read_text())
        self.assertEqual(results["source_sha256"], fanout.hashes())
        self.assertEqual(results["revision"], fanout.sweep.REV)
        self.assertEqual(results["words"], list(fanout.WORDS))
        self.assertEqual(results["step_ps"], fanout.STEP)
        for case, row in zip(fanout.trials(name), results["cases"], strict=True):
            with self.subTest(case=case):
                deck, meta = fanout.deck(*case, taper=name == "tapered")
                self.assertEqual(sha256(deck.encode()).hexdigest(), row["deck_sha256"])
                self.assertEqual(
                    case,
                    tuple(
                        row[k]
                        for k in ("corner", "pairs", "shared", "period_ps", "wire_um", "extracted")
                    ),
                )
                if "reject" in row:
                    continue
                self.assertEqual(row["and_events"], len(fanout.WORDS) * 4 * row["pairs"])
                for key in ("d_hold_ps", "min_recovery_margin_ps", "root_charge_fc", "supply_pj"):
                    self.assertGreater(row[key], 0)
                self.assertGreater(row["input_overlap_ps"][0], 0)
                for key in ("launch", "data", "fast", "output"):
                    for field in ("width_ps", "rise20_80_ps", "fall80_20_ps"):
                        lo, hi = row[key][field]
                        self.assertGreater(lo, 0)
                        self.assertLessEqual(lo, hi)
        return results["cases"]

    def test_netlist(self):
        for n in (2, 4):
            for shared in (True, False):
                with self.subTest(pairs=n, shared=shared):
                    text, m = fanout.deck("tt", n, shared, 1000)
                    cells = Counter(
                        line.split()[-1] for line in text.splitlines() if line.startswith("X")
                    )
                    cell = f"surf_tx{n}" if shared else "surf_tx"
                    self.assertEqual(cells[cell], 4)
                    self.assertEqual(cells["sand"], 4 * n)
                    self.assertEqual(cells["sbuf"], 0 if shared else 8 * (n - 1))
                    loads = Counter(x for pair in m["pairs"].values() for x in pair["drivers"])
                    for name in m["pairs"]:
                        self.assertEqual(loads[name], 0 if name.startswith("y") else 2)
                    self.assertEqual(m["trees"][0]["outputs"], 4)
                    self.assertEqual(len(set(m["nodes"])), len(m["nodes"]))

    def test_shared(self):
        rows = self.study("fanout")
        self.assertEqual(len(rows), 6)
        self.assertTrue(all("reject" not in row for row in rows))
        self.assertEqual(sum(row["and_events"] for row in rows), 432)

    def test_tapered(self):
        rows = self.study("tapered")
        self.assertEqual(len(rows), 6)
        self.assertTrue(all("reject" not in r for r in rows))
        self.assertEqual(sum(r["and_events"] for r in rows), 432)

    def test_accelerated(self):
        from surfing.io import accelerated as fast

        for name, profile in (("accelerated", fast.TABLE), ("ss2450", fast.SS2450)):
            cfg = fast.profile(profile)
            results = json.loads((HERE / f"{name}.json").read_text())
            self.assertEqual(
                results["source_sha256"],
                fanout.hashes()
                | {
                    p: sha256((fanout.SURF / p).read_bytes()).hexdigest()
                    for p in (profile, "io/accelerated.py")
                },
            )
            self.assertEqual(results["wn_um"], float(fast.WIDTH))
            self.assertEqual(results["step_ps"], {c: v["step_ps"] for c, v in cfg.items()})
            self.assertEqual(results["words"], list(fanout.WORDS))
            self.assertEqual(len(results["cases"]), 2 * len(cfg))
            self.assertEqual(
                {(r["pairs"], r["corner"]) for r in results["cases"]},
                {(n, c) for n in (2, 4) for c in cfg},
            )
            for r in results["cases"]:
                c, n = r["corner"], r["pairs"]
                text, meta = fast.deck(c, n, profile)
                self.assertEqual(sha256(text.encode()).hexdigest(), r["deck_sha256"])
                self.assertEqual(r["period_ps"], cfg[c]["period_ps"])
                self.assertEqual(meta["roots"][:4], cfg[c]["root_ps"])
                self.assertEqual(r["and_events"], n * 4 * len(fanout.WORDS))
                self.assertGreater(r["d_hold_ps"], 0)
                self.assertGreater(r["min_recovery_margin_ps"], 0)

    def test_long_wire(self):
        from surfing.io import wire

        data = json.loads((HERE / "wire.json").read_text())
        self.assertEqual(
            data["source_sha256"],
            fanout.hashes()
            | {
                p: sha256((fanout.SURF / p).read_bytes()).hexdigest()
                for p in ("io/margin.py", "io/wire.py")
            },
        )
        (row,) = data["cases"]
        text, _ = fanout.deck(*wire.CASE)
        self.assertEqual(row["deck_sha256"], sha256(text.encode()).hexdigest())
        self.assertEqual(row["wire_ff"], 140 * fanout.MET2[1])
        self.assertEqual(row["wire_ohm"], 140 * fanout.MET2[0])
        self.assertIn("runt", row["reject"])
        self.assertEqual(row["tx"]["weak"], len(fanout.WORDS))
        self.assertLess(row["tx"]["min_peak_vdd"], 0.65)
        self.assertGreater(row["tx"]["min_peak_vdd"], 0.5)
        self.assertEqual(row["and"]["count"], 96)
        self.assertEqual(row["and"]["weak"], 0)

    def test_fixed(self):
        from surfing.io import fixed

        cfg = fixed.accelerated.profile(fixed.TABLE)
        data = json.loads((HERE / "fixed.json").read_text())
        self.assertEqual(data["source_sha256"], fixed.hashes())
        self.assertEqual(data["wn_um"], float(fixed.accelerated.WIDTH))
        self.assertEqual(data["step_ps"], {c: row["step_ps"] for c, row in cfg.items()})
        self.assertEqual([r["corner"] for r in data["cases"]], list(fanout.CORNERS))
        for row in data["cases"]:
            c = row["corner"]
            text, meta = fixed.accelerated.deck(c, 4, fixed.TABLE)
            self.assertEqual(row["pairs"], 4)
            self.assertEqual(row["deck_sha256"], sha256(text.encode()).hexdigest())
            self.assertEqual(row["period_ps"], fanout.TAPERED_PERIOD[c])
            self.assertEqual(meta["roots"][:4], cfg[c]["root_ps"])
            self.assertEqual(row["and_events"], 96)
            self.assertGreater(row["d_hold_ps"], 0)
            self.assertGreater(row["min_recovery_margin_ps"], 0)

    def test_extracted_peak(self):
        from surfing.io import margin

        data = json.loads((HERE / "margin.json").read_text())
        self.assertEqual(
            data["source_sha256"],
            fanout.hashes()
            | {"io/margin.py": sha256((HERE / "margin.py").read_bytes()).hexdigest()},
        )
        for slow, row in zip((False, True), data["cases"], strict=True):
            text, _ = margin.deck(slow, margin.STEP)
            self.assertEqual(row["deck_sha256"], sha256(text.encode()).hexdigest())
            self.assertEqual(row["tx"]["count"], 96)
            self.assertEqual(row["and"]["count"], 96)
            self.assertEqual(row["and"]["weak"], 0)
            if slow:
                self.assertNotIn("reject", row)
                self.assertEqual(row["tx"]["weak"], 0)
                self.assertGreaterEqual(row["tx"]["min_peak_vdd"], 0.95)
            else:
                self.assertIn("runt", row["reject"])
                self.assertEqual(row["tx"]["weak"], 20)
                self.assertLess(row["tx"]["min_peak_vdd"], 0.9)

    def test_copy_paths(self):
        cases = self.study("comparison")
        self.assertEqual(len(cases), 20)
        nominal = self.study("fanout")
        for r in nominal:
            c, n, p = r["corner"], r["pairs"], r["period_ps"]
            (tree,) = [
                o
                for o in cases
                if o["corner"] == c
                and o["pairs"] == n
                and o["period_ps"] == p
                and not o["shared"]
                and not o["wire_um"]
                and not o["extracted"]
            ]
            self.assertNotIn("reject", tree)
            self.assertLess(r["root_to_and_ps"][1], tree["root_to_and_ps"][0])
            self.assertLess(r["supply_pj"], tree["supply_pj"])
        for row in cases:
            if row["wire_um"] and row["shared"]:
                self.assertIn("reject", row)
                if row["wire_um"] == 440:
                    self.assertLess(row["and_rises"], 96)
                else:
                    self.assertEqual(row["and_rises"], 96)
                    self.assertIn("runt", row["reject"])
            elif row["extracted"]:
                self.assertEqual("reject" in row, row["shared"] and row["pairs"] == 4)
            elif row["period_ps"] in (350, 550):
                self.assertEqual("reject" in row, row["period_ps"] == 350)
            elif row["wire_um"]:
                self.assertEqual("reject" in row, row["wire_um"] == 440)
                if row["wire_um"] == 440:
                    self.assertIn("runt", row["reject"])
                    self.assertLess(row["and_rises"], 96)
