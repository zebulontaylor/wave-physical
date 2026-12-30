"""Check generated clock wiring, capture indices and archived register margins."""

from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.sync import check, cone, probe, registered
from surfing.tile.trace import events
from surfing.tile.run import graph


class ClockTest(unittest.TestCase):
    def test_loaded_tree(self):
        d = registered.design("tile")
        clock = d["clock"]
        self.assertEqual(len(clock["leaves"]), 8)
        self.assertEqual(set(clock["launch"] + clock["capture"]), set(clock["leaves"]))
        self.assertEqual(len(set(clock["drivers"])), 4)
        self.assertTrue(set(clock["drivers"]) <= set(clock["leaves"]))
        self.assertEqual(len(clock["launch"]), 64)
        self.assertEqual(len(clock["capture"]), 40)
        lines = d["deck"].splitlines()
        self.assertEqual(sum(x.endswith(" dfxtp_1") for x in lines), 104)
        self.assertEqual(sum(x.endswith(" clkdlybuf4s25_1") for x in lines), 4)
        for bank in ("launch", "capture"):
            for i, leaf in enumerate(clock[bank]):
                self.assertIn(f"X{bank}{i} {leaf} ", d["deck"])
        self.assertEqual([x.split()[1] for x in lines if x.startswith("V")],
                         ["vdd", "clk", "clear", *(f"ext{j}" for j in range(64))])

    def test_split_preserves_datapath(self):
        base = registered.design("tile", "tt", 1000)
        split = registered.design("tile", "tt", 1000, split=True)
        tree = split["clock"]
        self.assertEqual(tree["drivers"], base["clock"]["drivers"])
        self.assertEqual(set(tree["launch"]), set(tree["drivers"]))
        self.assertFalse(set(tree["capture"]) & set(tree["launch"]))
        self.assertEqual(len(tree["cells_and_wires"]), len(base["clock"]["cells_and_wires"])+1)
        self.assertEqual(tree["cells_and_wires"][-1], "Claunch_root clk 0 0.0357554p")
        self.assertEqual(split["deck"].split("Xb0_delay ")[1], base["deck"].split("Xb0_delay ")[1])
        for leaf in tree["leaves"]:
            launch = leaf in tree["drivers"]
            bank = tree["launch"] if launch else tree["capture"]
            self.assertEqual(bank.count(leaf), 16 if launch else 10)
            source = "clk" if launch else "clknet_0_clk"
            self.assertIn(f" {source} 0 0 vdd vdd {leaf} clkbuf_4", split["deck"])

    def test_crossings(self):
        # The initial operating point is unspecified until the first active edge.
        good = dict(rise_ps=[4, 13], fall_ps=[5, 34])
        args = ([0, 1, 1, 0], [0, 10, 20, 30], [6, 16, 26, 36])
        self.assertEqual(check.check_changes("q", good, *args), [3, 4])
        for change in ([4, 9], [4, 23], [4], [4, 13, 17], [4, 13, 38]):
            with self.subTest(rises=change), self.assertRaises(ValueError):
                check.check_changes("q", dict(good, rise_ps=change), *args)

    def test_adder_patterns(self):
        words = registered.WORDS["add2"]
        self.assertEqual(set(words), set(range(16)))
        self.assertEqual(words[1], words[2])


class EvidenceTest(unittest.TestCase):
    def test_width_probe(self):
        self.check_probe("widths.json", [True, True, False])
        self.check_probe("widths_split.json", [True], split=True)

    def check_probe(self, filename, expected, split=False):
        trials = json.loads((HERE / filename).read_text())
        self.assertEqual([r["passed"] for r in trials], expected)
        limits = json.loads((HERE / "limits.json").read_text())
        for row in trials:
            d = probe.probe(row["corner"], row["period_ps"], split=split)
            self.assertEqual(row["deck_sha256"], sha256(d["deck"].encode()).hexdigest())
            self.assertEqual(set(row["leaves"]), set(d["clock"]["leaves"]))
            costs = check.budgets(row["period_ps"], limits[row["corner"]+"_tree"])
            slack = []
            for pin in row["leaves"].values():
                for level in ("high", "low"):
                    margin = pin[level+"_ps"][0] - costs["clock_"+level]
                    self.assertAlmostEqual(pin[level+"_slack_ps"], margin, places=3)
                    slack.append(margin)
            self.assertEqual(min(slack) >= 0, row["passed"])

    def test_cone_overlap(self):
        d = cone.circuit()
        row = json.loads((HERE / "cone.json").read_text())
        self.assertEqual(row["deck_sha256"], sha256(d["deck"].encode()).hexdigest())
        self.assertEqual(row["input_ids"], d["tx"])
        self.assertEqual(row["output_id"], d["graph"]["outputs"][0])
        self.assertEqual(row["gates"], len(d["active"]) - len(d["tx"]))
        self.assertEqual(row["capture"], [0, 0, 1, 0])
        data = {i:events((f"t{i}", f"n{i}"), row["edges"])
                for i in row["input_ids"]+[row["output_id"]]}
        output = data[row["output_id"]]
        for j, lead in enumerate(row["before_old_output_ps"]):
            latest = max(data[i][j+1][0] for i in row["input_ids"])
            self.assertGreater(lead, 0)
            self.assertAlmostEqual(lead, output[j][0]-latest, places=3)
        self.assertGreater(min(row["worst_slack_ps"].values()), 0)

    def test_registers(self):
        for corner in ("tt", "ff", "ss"):
            self.assertTrue((HERE / f"add2_{corner}.json").exists())
        for corner in ("tt", "ff"):
            self.assertTrue((HERE / f"tile_{corner}.json").exists())
        self.assertTrue((HERE / "split/tile_tt.json").exists())
        for path in sorted(HERE.glob("**/*_??.json")):
            name, corner = path.stem.split("_")
            split = path.parent.name == "split"
            with self.subTest(name=name, corner=corner, split=split):
                d = registered.design(name, corner, 1000 if split else None, split=split)
                saved = json.loads(path.read_text())
                self.assertEqual(saved["deck_sha256"], sha256(d["deck"].encode()).hexdigest())
                self.assertEqual(saved["source"], d["source"])
                self.assertEqual(saved["clock"], d["clock"])
                self.assertEqual(saved["capture_cycles"], 2)
                self.assertEqual(saved["useful"], d["useful"])
                self.assertEqual(len(saved["capture"]), d["useful"])
                roots = saved["edges"]["clk"]["rise_ps"]
                period = d["source"]["period_ps"]
                self.assertEqual(len(saved["root_intervals_pj"]), len(roots))
                clocked = sum(saved["root_intervals_pj"])
                total = clocked + saved["before_first_edge_pj"] + saved["after_last_period_pj"]
                self.assertAlmostEqual(saved["supply_energy_pj"], total, delta=2e-5)
                if name == "tile":
                    self.assertEqual(saved["clocked_burst_pj"], round(clocked, 6))
                    for key, span in (("d_pre_ps", "setup"), ("d_post_ps", "hold")):
                        bound = saved["measured_ps"][span][0]
                        self.assertTrue(all(row[key] >= bound for row in saved["capture"]))
                    arithmetic = {n["id"] for n in d["graph"]["nodes"] if n["op"] != "sbuf"}
                    results = d["graph"]["outputs"]
                    self.assertEqual(len(saved["overlap"]), len(roots)-1)
                    for j, transition in enumerate(saved["overlap"], start=1):
                        last = max(saved["inputs"][j]["rise_ps"])
                        outputs = saved["outputs"][j-1]["rise_ps"]
                        self.assertEqual(transition["new_launch"], j)
                        pending = sum(i in arithmetic and time > last
                                      for i, time in zip(results, outputs, strict=True))
                        if split:
                            self.assertGreaterEqual(transition["old_arithmetic_pending"], pending)
                            self.assertLess(last, min(outputs))
                        else:
                            self.assertEqual(transition["old_arithmetic_pending"], pending)
                        self.assertAlmostEqual(transition["before_first_old_output_ps"],
                                               min(outputs)-last, places=3)
                        self.assertAlmostEqual(transition["before_last_old_output_ps"],
                                               max(outputs)-last, places=3)
                for i, row in enumerate(saved["capture"]):
                    word = d["source"]["words"][i]
                    self.assertEqual(row["launch"], i)
                    self.assertEqual(row["launch_root_ps"], roots[i])
                    self.assertEqual(row["capture_root_ps"], roots[i+2])
                    self.assertEqual(row["q_read_ps"], roots[i+2]+.9*period)
                    self.assertEqual(row["actual"], graph.reference(name, word))
                bounds = json.loads((HERE / "limits.json").read_text())
                limits = bounds[corner + ("_tree" if name == "tile" else "")]
                self.assertEqual(saved["limits"], limits)
                guard = check.budgets(period, limits)
                self.assertEqual(saved["budget_ps"], guard)
                for key, cost in guard.items():
                    slack = saved["measured_ps"][key][0] - cost
                    self.assertGreaterEqual(slack, 0, key)
                    self.assertAlmostEqual(saved["worst_slack_ps"][key], slack, places=3)


if __name__ == "__main__":
    unittest.main()
