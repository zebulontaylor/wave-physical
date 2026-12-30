"""Check the reduced libraries, held-out carry failure and matched pulse replay."""

import json
import unittest
from collections import defaultdict
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory

from surfing.layout.compare import flatten, match, read
from surfing.relay_trim import current, deck, layout, phase, replay, routed

HERE = deck.HERE
FOLDED = deck.folded.FAMILY
BASE = HERE.parent / "folded_rc/evidence"


def load(case, folder=HERE / "evidence"):
    return json.loads((folder / f"{case}.json").read_bytes())


def reference(burst, period):
    label = "carry" if burst == "carry" else "tt"
    return load(f"routed_{label}{period}", BASE)


class LibraryTests(unittest.TestCase):
    def test_masks(self):
        control = load("folded", FOLDED)["cells"]
        original = read((FOLDED / "folded.spice").read_text())
        for profile, changed in layout.FAMILIES.items():
            info = load(profile, HERE)
            self.assertEqual(info["profile"], profile)
            self.assertEqual((info["abutment"]["items"], info["abutment"]["instances"]), (0, 20))
            src = layout.source(profile)
            self.assertEqual(info["schematic_sha256"], sha256(src.encode()).hexdigest())
            for path, digest in info["sha256"].items():
                self.assertEqual(sha256((HERE / path).read_bytes()).hexdigest(), digest)
            models = read((HERE / f"{profile}.spice").read_text())
            self.assertEqual(set(models), set(control))
            for name, (ports, params, body) in models.items():
                with self.subTest(profile=profile, cell=name):
                    cell, old = info["cells"][name], control[name]
                    for key in ("directions", "ports", "height_um"):
                        self.assertEqual(cell[key], old[key])
                    self.assertEqual(ports, old["ports"])
                    self.assertEqual(params, {})
                    self.assertEqual(cell["drawn_fets"], old["drawn_fets"] - 2 * (name in changed))
                    if name not in changed:
                        self.assertEqual(models[name], original[name])
                        self.assertEqual(cell["pin_centres_nm"], old["pin_centres_nm"])
                    self.assertTrue(cell["gds_roundtrip_match"] and cell["mos_graph_match"])
                    self.assertEqual((cell["access_drc_errors"], cell["drc_errors"]), (0, 0))
                    devices, caps = [], defaultdict(Decimal)
                    for tokens, options in body:
                        if tokens[0].startswith("x"):
                            devices.append((tokens, options))
                        else:
                            _, a, b, value = tokens
                            self.assertNotEqual(a, b)
                            self.assertTrue(value.endswith("f"))
                            for pin in (a, b):
                                caps[pin] += Decimal(value[:-1])
                    self.assertEqual(
                        {k: float(v) for k, v in caps.items()}, cell["incident_wire_ff"]
                    )
                    physical = list(flatten({name: (ports, {}, devices)}, name))
                    match(list(flatten(read(src), name)), physical, {k: k for k in ["0", *ports]})
                    fast = [(kind, w) for kind, _, w, (_, g, _, _) in physical if g == "fast"]
                    expected = [("sky130_fd_pr__pfet_01v8", Decimal("1.2"))] * 2
                    if name not in changed:
                        expected += [("sky130_fd_pr__nfet_01v8", Decimal("0.8"))] * 2
                    self.assertCountEqual(fast, expected)
        trimmed = read((HERE / "trimmed.spice").read_text())
        selected = read((HERE / "relay_and.spice").read_text())
        for name in ("sbuf", "sand"):
            self.assertEqual(trimmed[name], selected[name])

    def test_relay_geometry(self):
        # Recreate the relay with its widened first contact interval.
        with TemporaryDirectory() as root:
            src = Path(root) / "source.spice"
            src.write_text(layout.source("relay_and"))
            pair, cell, stats = layout.synthesize(src, "sbuf")
            expected = load("relay_and", HERE)["cells"]["sbuf"]
            self.assertEqual(cell.width, 8 * 460)
            self.assertEqual(stats, expected["route"])
            self.assertEqual(sha256(cell.script().encode()).hexdigest(), expected["tcl_sha256"])
            self.assertIn(
                layout.fold.macro(cell, layout.fold.directions(pair)),
                (HERE / "relay_and.lef").read_text(),
            )

    def test_area(self):
        graph = routed.compare.graph()
        for mode, counts, area in (
            ("all", {"sbuf": 58, "sand": 70, "smaj": 54}, 630.6048),
            ("relay_and", {"sbuf": 58, "sand": 70}, 495.4752),
        ):
            nodes = deck.choose(graph, mode)
            delta = deck.cost("trimmed", nodes)
            self.assertEqual(delta["counts"], counts)
            self.assertEqual(delta["area_saved_um2"], area)
            self.assertEqual(delta["devices_saved"], 2 * sum(counts.values()))
            self.assertEqual(deck.cost("clamped", nodes)["area_saved_um2"], 0)


class ElectricalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graph = routed.compare.graph()

    def test_phase_screen(self):
        cases = load("phase")
        for key, row in cases.items():
            mode, burst = key.split("_")
            ref = reference(burst, 640) if mode == "original" else load(key)
            self.assertEqual(row["samples_sha256"], ref["samples_sha256"])
            truth = [phase.expected(self.graph, w) for w in ref["source"]["words"]]
            self.assertEqual(len(row["rise_fs"]), 182)
            for gate in deck.choose(self.graph, "all"):
                i = gate["id"]
                data, fast, low = row["rise_fs"][str(i)]
                self.assertEqual([t > 0 for t in data], [a[i] for a in truth])
                self.assertEqual(len(fast), len(data))
                self.assertTrue(all(a < b for a, b in zip(low, fast, strict=True)))
        before = [130, 143, 153, 155, 162, 172, 245, 258, 271, 281, 283, 284, 292, 293, 294, 295]
        self.assertEqual(phase.screen(cases["original_standard"], 50), before)
        self.assertEqual(
            phase.screen(cases["original_carry"], 50), sorted((set(before) - {245}) | {189, 200})
        )
        for burst in deck.INPUTS:
            self.assertEqual(phase.screen(cases[f"original_{burst}"], 10), [])

    def check_signals(self, row):
        self.assertEqual(row["corner"], "tt")
        self.assertEqual(row["data_offset_ps"], 70)
        self.assertEqual(row["annotation"]["generated_masters"], 387)
        self.assertTrue(row["annotation"]["coupled"])
        self.assertEqual(len(row["handoffs"]), 5)
        self.assertGreater(min(x["tx_lead_ps"] for x in row["handoffs"]), 0)
        self.assertGreater(min(row["old_arithmetic_during_tx"]), 0)
        self.assertGreater(min(row["min_hold_ps"], row["min_setup_ps"]), 0)
        for group, count in {
            "taps": 72,
            "timing": 1644,
            "transmitters": 384,
            "gates": 1452,
            "logic_inputs": 3204,
            "receiver_inputs": 60,
        }.items():
            q = row["quality"][group]
            self.assertEqual((q["observed_rises"], q["incomplete_groups"]), (count, 0))
            self.assertLess(q["max_reset"]["volts"], 0.18)
            self.assertGreater(q["min_peak"]["volts"], 1.62)

    def test_projection(self):
        for burst, period in (("standard", 640), ("carry", 640), ("carry", 680)):
            name = deck.case_id("all", burst, False, period)
            row = load(name)
            self.check_signals(row)
            ref = reference(burst, period)
            self.assertEqual(ref["verdict"], "pass")
            self.assertEqual(row["source"], ref["source"])
            self.assertEqual(row["annotation"]["original_deck_sha256"], ref["deck_sha256"])
            self.assertEqual(row["annotation"]["spef_sha256"], ref["annotation"]["spef_sha256"])
            alt = sha256(deck.library(False).encode()).hexdigest()
            self.assertEqual(row["includes_sha256"], {**ref["includes_sha256"], "alt.spice": alt})
            self.assertEqual(row["annotation"]["projected_cell_area_um2"], 10347.424)
            if burst == "standard":
                self.assertEqual(row["verdict"], "pass")
                self.assertTrue(row["energy_per_launch_pj"] < 0.71 * ref["energy_per_launch_pj"])
                self.assertEqual(row["common_q_bands_ps"], [[1872.5, 1997.5]])
            else:
                self.assertEqual(row["verdict"], "fail")
                self.assertEqual(set(row["errors"]), {"q", "fixed_read"})
                self.assertEqual(row["common_q_bands_ps"], [])
                witness = row["bit8"]
                self.assertEqual(witness["q8"]["fall_ps"], [])
                self.assertGreater(min(witness["q8_min_read_v"]), 1.62)
                pulse = witness["pair_events_ps"]["rx8"][3]
                self.assertEqual(pulse[2], 0)
                self.assertEqual(pulse[1], 99.785 if period == 640 else 120.388)

    def check_reads(self, row):
        truth = [deck.folded.graph.reference("dot4", w) for w in row["source"]["words"]]
        center = row["fixed_read_ps"]
        self.assertEqual(row["verdict"], "pass")
        self.assertEqual(row["errors"], {})
        self.assertIn(center, row["guarded_read_ps"])
        self.assertTrue(
            any(a <= center - 20 and center + 20 <= b for a, b in row["common_q_bands_ps"])
        )
        self.assertEqual(
            [r["delay_ps"] for r in row["fixed_trials"]], [center - 20, center, center + 20]
        )
        for trial in row["fixed_trials"]:
            self.assertNotIn("failure", trial)
            self.assertEqual(trial["bad_bits"], 0)
            self.assertEqual([int(item["high"], 16) for item in trial["reads"]], truth)
            self.assertFalse(any(int(item["unknown"], 16) for item in trial["reads"]))

    def test_retain_majority(self):
        for burst in deck.INPUTS:
            row = load(f"relay_and_{burst}_680")
            self.check_signals(row)
            self.check_reads(row)
            ref = reference(burst, 680)
            a = row["annotation"]
            self.assertTrue(a["inherited_wires"])
            self.assertEqual(a["original_deck_sha256"], ref["deck_sha256"])
            self.assertEqual(a["spef_sha256"], ref["annotation"]["spef_sha256"])
            self.assertEqual(a["projected_cell_area_um2"], 10482.5536)
            self.assertEqual(a["substitution"]["counts"], {"sand": 70, "sbuf": 58})
            self.assertEqual(row["area_projection"], deck.folded.projection(dict(row, name="dot4")))
            self.assertLess(row["energy_per_launch_pj"], 0.8 * ref["energy_per_launch_pj"])
            self.assertEqual(row["fixed_read_ps"], 1960)
            self.assertTrue(row["alternate_guarded"])
            self.assertEqual(row["alternate_read_ps"], 1950)
            later = row["cross_extractor"]
            self.assertEqual(later["read_ps"], 2000)
            self.assertTrue(later["guarded"])
            self.assertEqual([r["bad_bits"] for r in later["trials"]], [0, 0, 0])
            if burst == "carry":
                self.assertEqual(len(row["bit8"]["q8"]["fall_ps"]), 2)
                self.assertEqual(
                    [row["bit8"]["pair_events_ps"]["rx8"][j][1] for j in (3, 5)], [193.875, 192.706]
                )

    def test_folded_control(self):
        early, late = (load(f"fixed_original_{case}") for case in ("early", "late"))
        for d in (early, late):
            self.check_reads(d)
            self.check_signals(d)
            self.assertEqual(d["annotation"], reference("standard", 680)["annotation"])
        actual = routed.compare.deltas(early, late)
        self.assertEqual(actual, load("fixed_original_motion"))
        self.assertGreater(actual["moved"]["tx"]["median"], 38)
        self.assertLess(actual["moved"]["rx"]["median"], 6.3)

    def test_meter_connections(self):
        control = deck.folded.shared((FOLDED / "folded.spice").read_text())
        smaller = deck.folded.shared((HERE / "relay_and.spice").read_text())
        for kind in current.local.TARGETS.values():
            for mode in current.MODES:
                lib = smaller if mode == "removed" else control
                body, ports = current.instrument(lib, kind, mode)
                self.assertEqual(ports, [] if mode == "removed" else ["yt", "yf"])
                # Joining the zero-volt probes and restoring clamped gates must
                # recover the unmodified model, including every capacitor.
                rows = body.splitlines()
                rows[0] = rows[0].replace("_meter", "").removesuffix(" supply_yt supply_yf")
                for j, line in enumerate(rows):
                    p = line.split()
                    if line.startswith("M") and any(x.startswith("supply_") for x in p):
                        self.assertEqual(p[2], "0" if mode == "clamped" else "fast")
                        self.assertIn("nfet", p[5])
                        p[2] = "fast"
                        for k in (1, 3):
                            if p[k].startswith("supply_"):
                                self.assertEqual(p[k], "supply_" + p[4 - k])
                                p[k] = "vdd"
                        rows[j] = " ".join(p)
                self.assertIn("\n".join(rows), lib)

    def test_inactive_branch_energy(self):
        data = load("current")
        self.assertEqual(data["source_sha256"], reference("standard", 680)["samples_sha256"])
        for mode, case in data["cases"].items():
            self.assertEqual((case["pins"], case["resistors"], case["capacitors"]), (45, 8, 65))
            self.assertEqual(len(case["aliases"]), 10)
            self.assertLess(max(d for _, d in case["aliases"].values()), 2.11)
            for name, cell in case["cells"].items():
                self.assertIsNone(cell["issue"])
                ref = data["baseline"][name]
                self.assertEqual([p[2] for p in cell["pulses"]], [p[2] for p in ref["pulses"]])
                self.assertEqual(cell["fast"]["rise_ps"], ref["fast"]["rise_ps"])
                residual = max(
                    abs(a[0] - b[0]) for a, b in zip(cell["pulses"], ref["pulses"], strict=True)
                )
                self.assertLess(residual, 0.11 if mode == "original" else 2.2)
                energy = cell["energy_fj"]
                self.assertEqual(len(energy["cell"]), 6)
                if mode == "removed":
                    self.assertEqual(set(energy), {"cell"})
                    self.assertLess(mean(energy["cell"]), 90)
                    continue
                low = [energy["yf" if b else "yt"][j] for j, (_, _, b) in enumerate(cell["pulses"])]
                high = [
                    energy["yt" if b else "yf"][j] for j, (_, _, b) in enumerate(cell["pulses"])
                ]
                if mode == "original":
                    self.assertGreater(mean(low), 110)
                    self.assertLess(abs(mean(high)), 0.21)
                    self.assertGreater(mean(low), mean(energy["cell"]) / 2)
                else:
                    self.assertLess(max(map(abs, low + high)), 0.001)
                    self.assertLess(mean(energy["cell"]), 92)

    def test_carry_replay(self):
        record = load("replay_640")
        self.assertEqual(record["source_sha256"], load("all_carry")["samples_sha256"])
        full = record["full"]["probes"]["rx8"]["ordered"]
        probes = record["cases"]
        self.assertEqual(set(probes), set(replay.MODES))
        for mode, row in probes.items():
            self.assertEqual((row["ports"], row["resistors"], row["capacitors"]), (61, 20, 121))
            self.assertEqual(row["aliases"], probes["trimmed"]["aliases"])
            self.assertEqual(len(row["aliases"]), 14)
            self.assertLess(max(d for pin, d in row["aliases"].values()), 13.1)
            suffix = {"trimmed": "_alt", "clamped": "_clamp", "restored": ""}[mode]
            for i in replay.CHAIN:
                self.assertEqual(row["masters"][f"Xg{i}"], "smaj" + suffix)
            self.assertEqual([t["delay_ps"] for t in row["reads"]], [1900, 1920, 1940])
            faults = [t["bad_bits"] for t in row["reads"]]
            self.assertEqual(faults, [0, 0, 0] if mode == "restored" else [2, 2, 2])
            pulse = row["probes"]["rx8"]
            if mode == "clamped":
                self.assertEqual(pulse["issue"], "runt")
            else:
                self.assertIsNone(pulse["issue"])
                self.assertEqual([p[2] for p in pulse["ordered"]], [p[2] for p in full])
                if mode == "restored":
                    self.assertEqual(len(row["q8"]["fall_ps"]), 2)
                    self.assertGreater(pulse["ordered"][3][1], 190)
                else:
                    self.assertAlmostEqual(pulse["ordered"][3][1], full[3][1], delta=0.4)


if __name__ == "__main__":
    unittest.main()
