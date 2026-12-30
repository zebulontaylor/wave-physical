"""Check archived timing arithmetic without an OpenROAD installation."""

import csv
import sys
from pathlib import Path
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from pareto.route.paths import aperture, critical
from pareto.route.run import validate
from screen import CORNERS, digest
from trial import read


class PathTests(unittest.TestCase):
    def test_aperture_uses_both_edges_on_the_same_pin(self):
        rows = [dict(name=f"{name}:{edge}", setup_ps=s, hold_ps=h)
                for name, edge, s, h in [("a", "rise", 55, -3), ("a", "fall", 70, -20),
                                         ("b", "rise", 20, 4), ("b", "fall", 19, -6)]]
        self.assertEqual(aperture(rows), dict(max_setup_ps=70, max_hold_ps=4,
                                               max_same_pin_aperture_ps=67, aperture_pin="a"))
        with self.assertRaises(ValueError):
            aperture(rows[:-1])
        with self.assertRaises(ValueError):
            aperture(rows + rows[:1])

    def test_critical_reconstructs_total(self):
        path = """Startpoint: A (rising edge)
Endpoint: B (rising edge)
Path Type: max
 0.02 0.32 ^ A/CLK (dfxtp)
 0.20 0.52 v A/Q (dfxtp)
 0.01 0.53 v gate/A (xor2)
 0.10 0.63 v gate/X (xor2)
 0.01 0.64 v B/D (dfxtp)
 0.02 10.30 ^ B/CLK (dfxtp)
 0.00 10.30 clock reconvergence pessimism
 -0.05 10.25 library setup time
 9.61 slack (MET)
"""
        timing = critical(path, "setup")
        self.assertEqual(timing["wire_ps"], 20)
        self.assertEqual(timing["logic_ps"], 100)
        self.assertEqual(timing["bound_ps"], 390)
        with self.assertRaises(ValueError):
            critical(path.replace("9.61", "9.62"), "setup")

    def test_proof_and_edge_must_match(self):
        proof = dict(top="tiledcompact_pipe", equivalent=True, capture_edge=4,
                     registers=160, output_bits=40, rtl_sha256={"tile": "hash"},
                     mapped_sha256="map", cells_sha256="lib", proof_sha256="proof")
        spec = dict(top=proof["top"], pipeline_cycles=3, midpoint_bits=56, rtl_equivalence=proof,
                    stage_widths=[64, 32, 24, 40])
        args = (spec, {"mapped.v": "map", "proof.ys": "proof"}, proof["rtl_sha256"], "lib")
        self.assertEqual(validate(*args), (3, (64, 40, 56)))
        spec["pipeline_cycles"] = 4
        with self.assertRaises(ValueError):
            validate(*args)

    def test_archives(self):
        files = list(HERE.glob("*.json"))
        self.assertGreaterEqual(len(files), 3)
        for path in files:
            data = read(path)
            self.assertEqual(path.stem, data["trial"])
            self.assertEqual(data["sha256"]["measure.tcl"], digest(HERE / "measure.tcl"))
            self.assertEqual(data["core_um"], 260)
            self.assertEqual(data["uncertainty_ps"], 20)
            self.assertEqual(data["clock_sinks"], sum(data["stage_widths"]))
            self.assertEqual(data["clock_sinks"], sum(data["bits"]))
            self.assertEqual(len(data["stage_widths"]), 2 if data["wave"] else data["cycles"] + 1)
            self.assertEqual(set(data["corners"]), set(CORNERS))
            for corner in data["corners"].values():
                self.assertEqual(corner["ideal_floor_ps"], max(corner["pulse_floor_ps"],
                                 corner["max_same_pin_aperture_ps"] + 40))
                for check, sign in (("setup", 1), ("hold", -1)):
                    p = corner[check]
                    total = (p["clock_to_q_ps"] + p["logic_ps"] + p["wire_ps"]
                             + p["launch_minus_capture_ps"] - p["crpr_ps"]
                             + sign * p[check + "_ps"])
                    self.assertAlmostEqual(total, p["bound_ps"], places=3)

    def test_measured_pulse_floor(self):
        with (HERE / "pulses.tsv").open() as f:
            rows = list(csv.DictReader(f, delimiter="\t"))
        expected = {(p.stem, c) for c in CORNERS for p in HERE.glob("*.json")}
        self.assertEqual(len(rows), len(expected))
        self.assertEqual({(r["trial"], r["corner"]) for r in rows}, expected)
        for row in rows:
            archive = read(HERE / (row["trial"] + ".json"))
            self.assertEqual(row["summary_sha256"], archive["sha256"]["summary.json"])
            floor = 2 * sum(float(row[k]) for k in ("required_ps", "lost_width_ps", "uncertainty_ps"))
            observed = archive["corners"][row["corner"]]["pulse_floor_ps"]
            self.assertEqual(int(row["period_floor_ps"]), observed)
            # OpenSTA reports width, requirement and slack at separate rounding steps.
            self.assertTrue(observed - 1.001 < floor < observed + 0.001)

    def test_shifted_interface(self):
        for file in (HERE / "shift").glob("*.json"):
            row = read(file)
            trial = read(HERE / file.name)
            self.assertEqual(row["trial_sha256"], trial["sha256"]["trial.json"])
            self.assertEqual(row["receiver_sha256"], digest(HERE.parents[1] / "boundary/results.json"))
            self.assertEqual(set(row["sources"]), {"root", "launch_zero", "capture_zero"})
            self.assertEqual(row["receiver_load_bits"], 40)
            for source in row["sources"].values():
                self.assertEqual(source["checked_edges"], 128)
                passed = all(source["worst"][check][check + "_slack_fs"] > 0
                             for check in ("setup", "hold"))
                self.assertEqual(passed, source["passed"])

    def test_refit_uses_same_seed(self):
        refit = read(HERE / "shift/seed/refit.json")
        seed = read(HERE / (refit["seed"] + ".json"))
        shifted = read(HERE / "tile_k3phase.json")
        self.assertEqual(seed["sha256"]["trial.json"], refit["seed_sha256"]["trial.json"])
        self.assertEqual(seed["tile_map_sha256"], shifted["tile_map_sha256"])
        self.assertEqual(seed["mapped_area_um2"], shifted["mapped_area_um2"])
        self.assertTrue(refit["unchanged_ports"])
        self.assertLessEqual(refit["moved_cells"], refit["cells"])
        self.assertLessEqual(refit["identical_net_records"], refit["nonclock_nets"])


if __name__ == "__main__":
    unittest.main()
