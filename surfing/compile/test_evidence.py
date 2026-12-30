"""Cross-check archived reports with the lowered graphs and physical cell views."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest

from surfing.compile.area import inventory
from surfing.compile.duty import screen
from surfing.compile.emit import PERIOD_PS, design, layout, metadata

EVIDENCE = Path(__file__).resolve().with_name("evidence")
ROOT = EVIDENCE.parents[3]
EDA = ROOT/"wave-eda"
EXAMPLES = runpy.run_path(str(EDA/"surfing/lower/examples.py"))["vectors"]
sys.path.insert(0, str(ROOT/"wave-lab"))
try:
    from reports.surfing.training import operating, predict
finally:
    sys.path.pop(0)


def reports():
    for path in sorted(EVIDENCE.rglob("*_wave_*.json")):
        if path.parent.name == "readout":
            continue
        yield path, json.loads(path.read_text())


class Evidence(unittest.TestCase):
    def replay_search(self, folder, graph):
        """Repeat the phase sweep from the saved digitized receiver buses."""
        plan = json.loads((folder/"plan.json").read_text())
        audit = json.loads((folder/"audit.json").read_text())
        policy = folder/"policy.json"
        settings = json.loads(policy.read_text())["settings"]
        train = plan["training"]
        hw = train["hardware"]
        selected = f"training_{hw['period_ps']}_{hw['high_ps']}_{hw['data_offset_ps']}"
        rows = list(zip(train["words"], train["expected"], strict=True))

        def replay(period, high, offset, tail):
            name = f"training_{period}_{high}_{offset}"
            saved = train if name == selected else (
                json.loads((folder/f"{name}_q.json").read_text()))
            return saved, predict.certificate(folder/f"{name}.json")

        ledger, forecast, first = operating.search(
            hw["corner"], graph, rows, replay, settings["periods"],
            duties=settings["duties"] or [500], offsets=settings["offsets"] or [70],
            screen=screen, recovery=0 if settings["duties"] or settings["offsets"] else 2)
        self.assertEqual(ledger, json.loads((folder/"selection.json").read_text()))
        self.assertEqual(forecast, plan)
        second = predict.certificate(folder/"holdout.json")
        self.assertEqual([first, second], audit["reports"])
        outcome = predict.audit(plan, audit["challenge"], [first, second])
        self.assertEqual(outcome, audit["outcome"])
        if outcome["release_code"] is None:
            self.assertFalse((folder/"summary.json").exists())
            self.assertFalse(outcome["checks"][1]["ok"])
            return
        summary = json.loads((folder/"summary.json").read_text())
        self.assertEqual(summary["policy_sha256"], sha256(policy.read_bytes()).hexdigest())
        self.assertEqual(outcome["release_code"], summary["release_code"])
        self.assertEqual([r["reserve_ps"] for r in outcome["checks"]], summary["reserve_ps"])
        for role in ("training", "holdout"):
            item = summary[role]
            path = folder/(item["folder"]+".json")
            self.assertEqual(item["results_sha256"], sha256(path.read_bytes()).hexdigest())
            report = json.loads(path.read_text())
            self.assertEqual(report["annotation"]["spef_sha256"], summary["spef_sha256"])
            self.assertEqual(report["graph_sha256"], summary["graph_sha256"])
            self.assertEqual(item["pj_per_launch"], round(report["energy_pj"]/item["launches"], 6))

    def test_coverage(self):
        for path, r in reports():
            with self.subTest(path=path):
                test = path.stem.endswith("_holdout")
                rows = [tuple(int(x, 16) for x in line.split())
                        for line in EXAMPLES(r["name"], test).splitlines()]
                self.assertEqual(rows, list(zip(r["source"]["words"], r["expected"], strict=True)))
                self.assertEqual(r["verdict"], "fail" if r["errors"] else "pass")
                if path.parent.name != "stress":
                    self.assertEqual(r["source"]["period_ps"], PERIOD_PS[r["corner"]])
                self.assertEqual(test, r["q"]["fixed"])
                self.assertEqual(r["coverage"]["q_bits"], len(rows)*r["cells"]["surf_rx"])
                self.assertGreater(r["energy_pj"], 0)
                if path.parent.name.startswith("routed"):
                    self.assertTrue(r["annotation"]["coupled"])
                    self.assertGreater(r["annotation"]["resistors"], 0)
                    self.assertEqual(r["quality"]["logic_inputs"]["groups"],
                                     r["coverage"]["gate_input_pairs"])
                    self.assertEqual(r["quality"]["receiver_inputs"]["groups"],
                                     r["coverage"]["receivers"])
                    if test:
                        plan = EVIDENCE/"routed"/"readout"/f"{r['name']}_{r['corner']}_plan.json"
                        prediction = json.loads(plan.read_text())["prediction"]
                        self.assertEqual(r["read_ps"], prediction["delay_ps"])
                if r["errors"]:
                    continue
                for key, bank in r["quality"].items():
                    self.assertEqual(bank["observed_rises"], len(rows)*bank["groups"])
                    self.assertEqual(bank["incomplete_groups"], 0)
                    self.assertGreaterEqual(bank["min_peak"]["volts"], .9*r["supply_v"])
                    self.assertLess(bank["max_reset"]["volts"], .1*r["supply_v"])
                self.assertGreater(min(v["ps"] for v in r["inputs_at_half_supply"].values()), 0)
                self.assertEqual(len(r["overlap"]), len(rows)-1)
                self.assertGreaterEqual(min(r["q"]["margin_ps"]), 20)
                self.assertEqual([int(row["high"], 16) for row in r["q"]["samples"]], r["expected"])
                self.assertFalse(any(row["bad_bits"] for row in r["q"]["samples"]))
                if test:
                    train = json.loads(path.with_name(path.stem.removesuffix("_holdout")+".json").read_text())
                    self.assertTrue(set(train["source"]["words"]).isdisjoint(r["source"]["words"]))
                    for key in ("cells", "profile", "includes_sha256", "graph_sha256", "corner"):
                        self.assertEqual(train[key], r[key])
                    self.assertEqual(train["annotation"].get("spef_sha256"),
                                     r["annotation"].get("spef_sha256"))

    def test_same_adder_at_each_corner(self):
        root = EVIDENCE/"automatic"
        ref = json.loads((EVIDENCE/"routed/add8_wave_tt.json").read_text())
        inputs = {}
        for corner in PERIOD_PS:
            folder = root/f"add8_wave_{corner}"
            ledger = json.loads((folder/"selection.json").read_text())
            selected = "training_{period_ps}_{high_ps}_{offset_ps}".format(**ledger)
            for role, stem in (("training", selected), ("holdout", "holdout")):
                report = json.loads((folder/(stem+".json")).read_text())
                self.assertEqual(report["graph_sha256"], ref["graph_sha256"])
                self.assertEqual(report["annotation"]["spef_sha256"], ref["annotation"]["spef_sha256"])
                self.assertEqual(report["corner"], corner)
                words = report["source"]["words"]
                self.assertEqual(inputs.setdefault(role, words), words)
                self.assertEqual(report["expected"], [(w >> 8) + (w & 255) for w in words])
                self.assertEqual(report["cells"], ref["cells"])
                reject = corner == "ss" and role == "holdout"
                self.assertEqual(report["errors"], {"driver": 1, "logic_input": 1} if reject else {})
                self.assertFalse(any(sample["bad_bits"] for sample in report["q"]["samples"]))
                self.assertEqual(report["coverage"]["launches"], 6)
        self.assertTrue(set(inputs["training"]).isdisjoint(inputs["holdout"]))
        failed = json.loads((root/"add8_wave_tt/training_640_320_70.json").read_text())
        self.assertEqual(failed["errors"], {"driver": 1, "logic_input": 1})
        self.assertGreater(failed["data_extrema"]["highest_trough"]["v"], .1*failed["supply_v"])

        expanded = root/"add8_wave_ss_expanded"
        first = json.loads((expanded/"training_2160_1080_70.json").read_text())
        self.assertEqual(first["source"]["words"], inputs["training"]+inputs["holdout"])
        self.assertEqual(first["errors"], {"driver": 1, "logic_input": 1})
        self.assertEqual(first["data_extrema"]["highest_trough"]["after_event"], 8)
        challenge = json.loads((expanded/"holdout.json").read_text())
        self.assertEqual(first["graph_sha256"], ref["graph_sha256"])
        self.assertEqual(challenge["annotation"]["spef_sha256"], ref["annotation"]["spef_sha256"])
        words = challenge["source"]["words"]
        self.assertTrue(set(words).isdisjoint(first["source"]["words"]))
        self.assertEqual(challenge["expected"], [(w >> 8) + (w & 255) for w in words])
        self.assertEqual(challenge["source"]["period_ps"], 2400)
        self.assertEqual(challenge["read_ps"], 5100)

    def test_longer_challenge(self):
        folder = EVIDENCE/"automatic/add8_wave_ss_expanded"
        plan = json.loads((folder/"plan.json").read_text())
        long = json.loads((folder/"long.json").read_text())
        audit = json.loads((folder/"long_audit.json").read_text())
        seen = set(plan["training"]["words"])
        seen.update(json.loads((folder/"holdout.json").read_text())["source"]["words"])
        for held in (False, True):
            seen.update(int(line.split()[0], 16)
                        for line in EXAMPLES("add8_wave", held).splitlines())
        self.assertEqual(len(seen), 26)
        words = long["source"]["words"]
        self.assertTrue(seen.isdisjoint(words))
        self.assertEqual(len(words), 16)
        self.assertEqual(len(set(words)), 16)
        self.assertEqual(long["expected"], [(w >> 8) + (w & 255) for w in words])
        details = json.loads((folder/"long_vectors.json").read_text())
        self.assertEqual(details["seed"], 4)
        self.assertEqual(details["excluded_inputs"], len(seen))
        reports = [predict.certificate(folder/f"{name}.json")
                   for name in ("training_2400_1200_70", "long")]
        self.assertEqual(reports, audit["reports"])
        self.assertEqual(predict.audit(plan, audit["challenge"], reports), audit["outcome"])
        self.assertEqual(audit["outcome"]["release_code"], 136)
        self.assertEqual(long["coverage"]["driver_events"], 2544)
        self.assertEqual(long["coverage"]["q_bits"], 144)

    def test_routed_replays(self):
        routes = EVIDENCE.parents[1]/"compile_route/evidence/routes"
        for top in ("add8_wave", "small_hd_wave"):
            baseline = EVIDENCE/"routed"
            key = top + "_tt"
            plan = json.loads((baseline/f"readout/{key}_plan.json").read_text())
            audit = json.loads((baseline/f"readout/{key}_audit.json").read_text())
            code = plan["prediction"]["code"]
            self.assertIsNotNone(code)
            self.assertEqual(code, audit["outcome"]["release_code"])
            fixed = plan["prediction"]["delay_ps"]
            for variant in ("", "_place", "_guides", "_both"):
                with self.subTest(top=top, variant=variant):
                    physical = json.loads((routes/f"{top}{variant}.json").read_text())
                    folder = EVIDENCE/("routed"+variant)
                    for role, suffix in enumerate(("", "_holdout")):
                        row = json.loads((folder/f"{key}{suffix}.json").read_text())
                        self.assertEqual(row["cells"], physical["counts"])
                        self.assertEqual(row["verdict"], "pass")
                        for field in ("route", "spef_sha256", "graph_sha256", "connected_pins"):
                            self.assertEqual(row["annotation"][field], physical["annotation"][field])
                        if not role:
                            self.assertEqual(row["deck_sha256"], physical["replay_deck_sha256"])
                        else:
                            self.assertEqual(row["read_ps"], fixed)
                        self.assertTrue(any(a+20 <= fixed <= b-20 for a,b in row["common_q_bands_ps"]))
                        ref = audit["reports"][role]
                        for field in ("source", "expected", "graph_sha256", "includes_sha256"):
                            self.assertEqual(row[field], ref[field])
                        if not variant:
                            self.assertEqual(row["samples_sha256"], ref["samples_sha256"])

    def test_stress_veto(self):
        path = EVIDENCE/"stress"
        plan = json.loads((path/"plan.json").read_text())
        audit = json.loads((path/"audit.json").read_text())
        self.assertIsNone(audit["outcome"]["release_code"])
        self.assertEqual(plan["prediction"]["delay_ps"], 1513.4375)
        for role, filename in enumerate(("add8_wave_tt", "add8_wave_tt_holdout")):
            r = json.loads((path/(filename+".json")).read_text())
            self.assertEqual(audit["reports"][role]["samples_sha256"], r["samples_sha256"])
            self.assertEqual(r["quality"]["gates"]["observed_rises"], 858)
            self.assertEqual(r["errors"], {"driver": 2} if role else {})
            self.assertFalse(any(row["bad_bits"] for row in r["q"]["samples"]))
        self.assertEqual(r["read_ps"], plan["prediction"]["delay_ps"])
        self.assertGreater(r["data_extrema"]["highest_trough"]["v"], .1*r["supply_v"])
        faster = json.loads((path/"add8_wave_tt_540.json").read_text())
        self.assertEqual(faster["quality"]["gates"]["observed_rises"], 856)
        self.assertEqual(faster["errors"], {"driver": 4})
        limits = json.loads((path/"limits.json").read_text())
        for key, entry in limits.items():
            report = json.loads((EVIDENCE/(key+".json")).read_text())
            self.assertEqual(entry["samples_sha256"], report["samples_sha256"])
            if key.endswith("_holdout"):
                self.assertEqual(report["read_ps"], plan["prediction"]["delay_ps"])
                self.assertEqual(report["errors"], {"driver": 2})
                self.assertEqual([v["pair"] for v in entry["driver"]["missed"]],
                                 [["t129", "n129"], ["t144", "n144"]])
                self.assertEqual(entry["driver"]["joint_low"]["samples"], 0)

    @unittest.skipUnless(shutil.which("yosys"), "needs Yosys to regenerate graphs")
    def test_regenerate(self):
        areas = json.loads((EVIDENCE/"areas.json").read_text())
        with tempfile.TemporaryDirectory() as tmp:
            graphs = {}
            for optimized in (False, True):
                for top in ("add8", "small_hd", "parity", "dot4"):
                    manifest, rtl = Path(f"frontend/{top}.json"), Path(f"../wave-array/rtl/{top}.sv")
                    if top == "add8":
                        manifest, rtl = Path("surfing/lower/add8.json"), Path("surfing/lower/add8.sv")
                    subprocess.run([sys.executable, "-B", "-m", "surfing.lower", manifest, rtl,
                                    "--out", tmp, *(["--optimize"] if optimized else [])],
                                   cwd=EDA, check=True, stdout=subprocess.DEVNULL)
                    g = json.loads((Path(tmp)/f"{top}_wave.json").read_text())
                    self.assertEqual(inventory(g), areas[len(graphs)])
                    graphs[optimized, g["name"]] = g
            self.assertEqual(len(graphs), len(areas))
            for folder in sorted((EVIDENCE/"automatic").glob("*")):
                top = json.loads((folder/"holdout.json").read_text())["name"]
                if top == "dot4_wave":
                    graph = json.loads((EVIDENCE.parents[1]/"compile_dot/automatic.json").read_text())
                else:
                    graph = graphs[False, top]
                with self.subTest(automatic=folder.name):
                    self.replay_search(folder, graph)
            for path, r in reports():
                graph = graphs[path.parent.name == "opt", r["name"]]
                rows = list(zip(r["source"]["words"], r["expected"], strict=True))
                schematic = design(graph, rows, r["corner"], period=r["source"]["period_ps"],
                                   step=r["step_ps"])
                d = layout(schematic)
                meta = metadata(d)
                for key in ("source", "supply_v", "temperature_c", "step_ps", "graph_sha256"):
                    self.assertEqual(meta[key], r[key])
                self.assertEqual(Counter(d["physical_kinds"].values()), r["cells"])
                for name, text in d["cell_files"].items():
                    self.assertEqual(sha256(text.encode()).hexdigest(), r["includes_sha256"][name])
                if r["annotation"].get("ideal"):
                    self.assertEqual(meta["deck_sha256"], r["deck_sha256"])
                else:
                    self.assertEqual(sha256(schematic["deck"].encode()).hexdigest(),
                                     r["annotation"]["ideal_deck_sha256"])
            for trial in json.loads((EVIDENCE/"stress/no_result.json").read_text()):
                self.assertTrue(trial["aborted"])
                self.assertIn("Timestep too small", trial["error"])
                rows = list(zip(trial["source"]["words"], trial["expected"], strict=True))
                d = design(graphs[False, trial["name"]], rows, trial["corner"],
                           period=trial["source"]["period_ps"], step=trial["step_ps"],
                           tail_cycles=trial["tail_cycles"])
                self.assertEqual(metadata(layout(d))["deck_sha256"], trial["deck_sha256"])


if __name__ == "__main__":
    unittest.main()
