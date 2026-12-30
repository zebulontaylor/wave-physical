"""Check physical models, inherited wiring, pulse captures and current samples offline."""

from copy import deepcopy
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from surfing.boost_power import cell, check, holdout, layout, loads, probe, run
from surfing.layout.compare import flatten, match, read

HERE = Path(__file__).resolve().parent
DATA = HERE / "evidence"


def load(name):
    return json.loads((DATA / f"{name}.json").read_bytes())


class LibraryTest(unittest.TestCase):
    def test_extraction(self):
        base = json.loads((run.folded.FAMILY / "folded.json").read_bytes())["cells"]
        for family in ("weak", "drive"):
            report = json.loads((HERE / f"{family}.json").read_bytes())
            src = layout.source(family == "drive")
            self.assertEqual(report["schematic_sha256"], sha256(src.encode()).hexdigest())
            self.assertEqual(report["abutment"]["items"], 0)
            self.assertEqual(report["abutment"]["instances"], 4 * len(report["cells"]))
            for name, digest in report["sha256"].items():
                self.assertEqual(run.folded.digest(HERE / name), digest)
            cells = read((HERE / f"{family}.spice").read_text())
            self.assertEqual(cells.keys(), report["cells"].keys())
            for name, (ports, params, devices) in cells.items():
                info = report["cells"][name]
                self.assertEqual(ports, base[name.removesuffix("_drive")]["ports"])
                self.assertFalse(info["access_drc_errors"] or info["drc_errors"])
                self.assertTrue(info["gds_roundtrip_match"] and info["mos_graph_match"])
                fets = [x for x in devices if x[0][0].startswith("x")]
                self.assertEqual(len(fets), info["drawn_fets"])
                actual = list(flatten({name: (ports, params, fets)}, name))
                match(list(flatten(read(src), name)), actual, {p: p for p in ["0", *ports]})
                biases = [w for kind, _, w, (_, g, _, _) in actual if "nfet" in kind and g == "fast"]
                self.assertEqual(biases, [] if name in ("sand", "sbuf") else [Decimal("0.45")] * 2)

    def test_threshold_includes_coupling_and_follows_branches(self):
        text = (
            "Xg43 at af bt bf ct cf fast t43 n43 vdd sxor3\n"
            "Rrc0 n43 sink 10\nCrc1 0 sink 15f\nCrc2 n43 victim 5f\nCrc3 t43 0 2f\n"
        )
        unchanged, info = loads.select(text)
        self.assertEqual(unchanged, text)
        self.assertEqual(info["selected_ff"], {})
        changed, info = loads.select(text.replace("15f", "15.01f"))
        self.assertEqual(info["selected_ff"], {"Xg43": [2, 20.01]})
        self.assertIn("vdd sxor3_drive\n", changed)
        with self.assertRaises(ValueError):
            loads.select(text.replace("5f", "5p"))

    def test_route_planner(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            files = {
                "graph.json": {"cells": {"custom": ["sxor3", {"yt": "a", "yf": "b"}]}},
                "rc.json": {"a": {"ground_ff": 10, "coupling_ff": 9},
                            "b": {"ground_ff": 12, "coupling_ff": 10}},
            }
            for key, value in files.items():
                (path / key).write_text(json.dumps(value))
            hashes = {key: run.folded.digest(path / key) for key in files}
            (path / "results.json").write_text(json.dumps({"sha256": hashes}))
            self.assertEqual(loads.route_plan(path)["masters"], {"custom": "sxor3_drive"})
            (path / "rc.json").write_text("{}")
            with self.assertRaises(ValueError):
                loads.route_plan(path)

    def test_independent_burst(self):
        training = set(run.challenge.EXCLUDED)
        for name in ("drive_standard", "drive_carry", "drive_challenge"):
            for w in load(name)["source"]["words"]:
                training.update((w & 65535, w >> 16))
        words = holdout.words()
        row = load("drive_holdout")
        self.assertEqual(row["source"]["words"], words)
        self.assertEqual(row["annotation"], load("drive_challenge")["annotation"])
        self.assertEqual(row["fixed_read_ps"], 2000)
        check.check_pass(row)
        self.assertEqual(len(words), len(holdout.TARGETS))
        halves = [a for w in words for a in (w & 65535, w >> 16)]
        self.assertEqual(len(set(halves)), len(halves))
        self.assertFalse(set(halves) & training)
        for w, target in zip(words, holdout.TARGETS, strict=True):
            if target is not None:
                self.assertEqual(check.graph.reference("dot4", w), target)


class ElectricalTest(unittest.TestCase):
    def test_matching_control(self):
        base, drive = load("folded_holdout"), load("drive_holdout")
        check.check_pass(base)
        self.assertEqual(drive["original_deck_sha256"], base["deck_sha256"])
        self.assertGreater(check.reduction(drive, base), 28)
        occupied = [check.energy(r, DATA / (r["mode"] + "_holdout.iv.gz"), occupied=True)
                    for r in (base, drive)]
        self.assertLess(occupied[1] / occupied[0], 0.72)
        self.assertLess(base["quality"]["gates"]["min_peak"]["volts"],
                        drive["quality"]["gates"]["min_peak"]["volts"])

    def test_fast_corner(self):
        row = load("drive_ff")
        check.check_pass(row)
        self.assertEqual(row["fixed_read_ps"], 1250)
        self.assertEqual(row["audit_start_ps"], 1500)
        self.assertEqual(row["startup"]["ramp_ps"], 900)
        self.assertEqual(row["startup"]["rx_above_half"], 0)
        self.assertLess(row["startup"]["powerup_q_max_v"], row["supply_v"] / 2)
        self.assertEqual(row["startup"]["from_power_on_verdict"], "fail")
        self.assertLess(row["startup"]["quiet_max_v"], row["supply_v"] / 10)
        self.assertEqual(row["startup"]["messages"], [])
        ref = json.loads((HERE.parent / check.REFERENCES["ff"]).read_bytes())
        self.assertGreater(check.reduction(row, ref), 28)
        row["audit_start_ps"] = 0
        with self.assertRaises(ValueError):
            check.reduction(row, ref)

    def test_slow_corner(self):
        row = load("drive_ss")
        self.assertEqual(row["verdict"], "fail")
        self.assertEqual(row["fixed_read_ps"], 6070)
        self.assertEqual(row["errors"]["receiver_runt"], 2)
        self.assertEqual(row["quality"]["receiver_inputs"]["observed_rises"], 60)
        self.assertLess(row["quality"]["gates"]["min_peak"]["volts"], 1.26)
        self.assertEqual(row["common_q_bands_ps"], [])
        self.assertEqual([trial["bad_bits"] for trial in row["fixed_trials"]], [5, 5, 4])

    def test_local_thresholds(self):
        data = load("probe")
        self.assertEqual(data["source_sha256"], load("weak_challenge")["samples_sha256"])
        self.assertEqual(data["upgraded_sha256"], load("drive_challenge")["samples_sha256"])
        light, heavy = sorted(data["targets_ff"], key=lambda g: max(data["targets_ff"][g]))
        self.assertLess(max(data["targets_ff"][light]), loads.LIMIT_FF)
        self.assertGreater(max(data["targets_ff"][heavy]), loads.LIMIT_FF)
        src = (HERE / "weak.spice").read_text()
        model = {
            "cell_files": {"folded.spice": run.folded.shared(src)},
            "deck": f"{light} test_xor\n{heavy} test_xor\n.endc\n",
        }
        cases = data["cases"]
        self.assertEqual(len({row["deck_sha256"] for row in cases.values()}), 6)
        for name in ("sxor3", "sxor3_drive"):
            for mv in (-25, 0, 25):
                case = cases[f"{name}_{mv}"]
                self.assertEqual(case["shift_mv"], mv)
                changed, offsets = probe.variant(model, name, mv)
                self.assertEqual(case["verified_offsets"], len(offsets))
                self.assertEqual(len(offsets), 20)
                lib = changed["cell_files"]["folded.spice"]
                self.assertEqual(sha256(lib.encode()).hexdigest(), case["cells_sha256"])
                for key in (light, heavy):
                    stats = case["readings"][key]
                    pulses = stats["pulses"]
                    baseline = data["original"][key]["pulses"]
                    self.assertEqual(len(pulses), 8)
                    self.assertEqual([x[2] for x in pulses], [x[2] for x in baseline])
                    if name == "sxor3" and mv == 0:
                        for a, b in zip(pulses, baseline, strict=True):
                            self.assertAlmostEqual(a[0], b[0], delta=0.39)
                    minimum = min(v for rail in stats["peak_v"].values() for v in rail)
                    if key == heavy and name == "sxor3":
                        self.assertEqual(stats["issue"], "runt")
                        self.assertLess(minimum, 1.62)
                    else:
                        self.assertIsNone(stats["issue"])
                        self.assertGreater(minimum, 1.73)

    def test_scaled_loads(self):
        source, changed = load("probe"), load("scaled")
        self.assertEqual(changed["source_sha256"], source["source_sha256"])
        heavy = max(source["targets_ff"], key=lambda k: max(source["targets_ff"][k]))
        peaks = {}
        for ff in (20, 25, 30):
            case = changed["cases"][f"scaled_{ff}"]
            self.assertEqual(case["shift_mv"], 25)
            self.assertEqual(case["verified_offsets"], 20)
            self.assertEqual(case["max_wire_ff"], ff)
            self.assertEqual(case["cells_sha256"], source["cases"]["sxor3_25"]["cells_sha256"])
            for key in source["targets_ff"]:
                row = case["readings"][key]
                self.assertEqual(row["issue"], "runt" if ff == 30 and key == heavy else None)
                peak = min(v for rail in row["peak_v"].values() for v in rail)
                self.assertLess(peak, peaks.get(key, 1.8))
                self.assertEqual(peak < 1.62, bool(row["issue"]))
                peaks[key] = peak

    def test_correction(self):
        early, late = load("drive_early"), load("drive_late")
        for row in (early, late):
            check.check_pass(row)
        shifts = check.correction(early, late)
        self.assertEqual(shifts["tx"]["events"], 192)
        self.assertEqual(shifts["rx"]["events"], 30)
        self.assertAlmostEqual(shifts["injection"]["median_ps"], 40, delta=0.1)
        self.assertLess(shifts["spine"]["max_ps"], 0.1)
        self.assertGreater(shifts["tx"]["median_ps"], 38)
        self.assertLess(shifts["rx"]["max_ps"], 16)
        for row in (early, late):
            row["motion"]["rx"][0][1] *= -1
        with self.assertRaises(ValueError):
            check.correction(early, late)

    def test_samples(self):
        summaries = {f.stem for f in DATA.glob("*.json")} - {"probe", "scaled"}
        self.assertEqual(summaries, {f.name.removesuffix(".iv.gz") for f in DATA.glob("*.iv.gz")})
        for path in DATA.glob("*.iv.gz"):
            name = path.name.removesuffix(".iv.gz")
            with self.subTest(name=name):
                row = load(name)
                self.assertEqual(name, row["mode"] + "_" + row["test"])
                check.energy(row, path)
                mode, test = row["mode"], row["test"]
                if test in check.REFERENCES:
                    ref = json.loads((HERE.parent / check.REFERENCES[test]).read_bytes())
                    check.reduction(row, ref)
                    self.assertEqual(row["original_deck_sha256"], ref["deck_sha256"])
                    if mode != "drive":
                        self.assertEqual(row["deck_sha256"], ref["deck_sha256"])
                if mode in ("weak", "drive"):
                    lib = (HERE / "weak.spice").read_text()
                    self.assertEqual(row["annotation"]["replacement_sha256"],
                                     run.folded.digest(HERE / "weak.json"))
                    if mode == "drive":
                        lib += (HERE / "drive.spice").read_text()
                        self.assertEqual(row["annotation"]["drive_sha256"],
                                         run.folded.digest(HERE / "drive.json"))
                elif mode == "folded":
                    lib = (run.folded.FAMILY / "folded.spice").read_text()
                else:
                    lib = cell.preview(mode)
                digest = sha256(run.folded.shared(lib).encode()).hexdigest()
                self.assertEqual(row["includes_sha256"]["folded.spice"], digest)
                if row["verdict"] == "pass":
                    check.check_pass(row)
                else:
                    self.assertTrue(row["errors"])

    def test_rejected_trials(self):
        self.assertIn("receiver_missing", load("no_boost_carry")["errors"])
        parity = load("parity_only_carry")
        self.assertEqual(parity["quality"]["receiver_inputs"]["incomplete_groups"], 0)
        self.assertEqual(parity["q8"]["fall_ps"], [])
        self.assertEqual(parity["common_q_bands_ps"], [])
        self.assertIn("q", parity["errors"])

    def test_loaded_repair(self):
        control = load("weak_challenge")
        self.assertEqual(control["quality"]["gates"]["min_peak"]["pin"], "n216")
        self.assertIn("data_runt", control["errors"])
        self.assertIn("q", control["errors"])
        self.assertLess(control["rx8"][2][1], 125)
        fixed = load("drive_challenge")
        self.assertEqual(fixed["source"], control["source"])
        self.assertGreater(fixed["rx8"][2][1], 160)
        self.assertLess(fixed["q8"]["fall_ps"][0], 3540)
        crosscheck = json.loads((HERE.parent / "rc_crosscheck/tt680/shared.json").read_bytes())
        for test in ("standard", "carry", "challenge"):
            row = load("drive_" + test)
            check.check_pass(row)
            path = HERE.parent / check.REFERENCES[test]
            ref = json.loads(path.read_bytes())
            if test != "challenge":
                baseline = crosscheck["checks"][path.stem]
                self.assertEqual(ref["samples_sha256"], baseline["samples_sha256"])
                self.assertIn(row["fixed_read_ps"], baseline["guarded_centers_ps"])
            self.assertGreater(check.reduction(row, ref), 28)
            a = row["annotation"]
            self.assertEqual(a["drive"]["selected_ff"], {"Xg216": [29.098603, 32.80522]})
            self.assertEqual(a["drive"]["pairs"], 54)
            self.assertLess(a["drive"]["largest_unchanged_ff"], loads.LIMIT_FF)
            self.assertAlmostEqual(a["projected_cell_area_um2"], 10505.0752)

    def test_reject_stale_result(self):
        row = load("drive_challenge")
        other = deepcopy(row)
        other["fixed_trials"][1]["reads"][0]["unknown"] = "0x1"
        with self.assertRaises(ValueError):
            check.check_pass(other)
        other["source"]["period_ps"] += 10
        with self.assertRaises(ValueError):
            check.reduction(row, other)
        other["energy_per_launch_pj"] -= 1
        with self.assertRaises(ValueError):
            check.energy(other, DATA / "drive_challenge.iv.gz")
