"""Offline checks for threshold selection, pin order and transient measurements."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from surfing.reference.reference import (ARCHIVE, ARITHMETIC, PERIOD, STEPS, analog, run, signal,
                                         source_hashes, split_commands, hd, check_cells)
from surfing.reference.measure import band, energy, shift_readbacks

EXTRACTED = {
    "tile_cm3100_tt_cellrc": ("tt", 1.80, 25, 3200, 15),
    "tile_cm3100_ss_n40C_1v60_6700": ("ss", 1.60, -40, 6700, 25),
}


class ReferenceTest(unittest.TestCase):
    def test_tt_early_captures(self):
        observations = json.loads((hd.HERE / "timing.json").read_text())
        pins = []
        for case in ("tile_cm3100_tt", "tile_cm3100_tt_cellrc"):
            case_data = json.loads((hd.HERE / "results" / f"{case}.json").read_text())
            view = observations[case]
            self.assertEqual(view["trace_payload_sha256"], case_data["trace_payload_sha256"])
            self.assertEqual(len(view["captures"]), 9)
            pins.append([(r["launch"], r["bit"], r["pin_d"]) for r in view["captures"]])
            self.assertEqual(len(set(pins[-1])), 9)
            for row in view["captures"]:
                current, following = case_data["results"][row["launch"]:row["launch"]+2]
                bit = row["bit"]
                self.assertEqual(row["captured"], current["actual"] >> bit & 1)
                self.assertEqual(row["expected"], current["expected"] >> bit & 1)
                self.assertEqual(row["following"], following["expected"] >> bit & 1)
                self.assertEqual(row["d_half_cycle_before"], row["expected"])
                self.assertEqual(row["d_at_clock"], row["captured"])
                delta = row["d_crossings_ps"][0] - row["local_clk_ps"]
                if case.endswith("_cellrc"):
                    self.assertEqual(row["captured"], row["expected"])
                    self.assertTrue(710 <= delta <= 1696)
                else:
                    self.assertNotEqual(row["captured"], row["expected"])
                    self.assertEqual(row["captured"], row["following"])
                    self.assertTrue(-183 <= delta <= -70)
        self.assertEqual(pins[0], pins[1])

    def test_archived_measurements(self):
        layouts = json.loads(ARCHIVE.read_text())
        paths = list((Path(__file__).parent / "results").glob("*.json"))
        expected = {f"{trial}_{corner}" for trial in PERIOD for corner in (*STEPS, "tt_split")}
        self.assertEqual({p.stem for p in paths}, expected | set(EXTRACTED))
        for path in paths:
            with self.subTest(path=path):
                case = json.loads(path.read_text())
                trial, corner = case["trial"], case["corner"]
                route = layouts[trial] if trial == "compact_cut15" else layouts["layouts"][trial]
                self.assertEqual(case["source_sha256"], source_hashes())
                self.assertEqual(case["route_sha256"], {n: route["sha256"][n]
                                                        for n in ("routed.v", "routed.spef")})
                self.assertEqual(case["cell_checks"]["combinational_rows"], 70)
                self.assertEqual(case["cell_checks"]["dff_bits"], 8)
                if path.stem in EXTRACTED:
                    self.assertEqual(trial, "tile_cm3100")
                    observed = (corner, case["supply_v"], case["temperature_c"],
                                case["period_ps"], case["step_ps"])
                    self.assertEqual(observed, EXTRACTED[path.stem])
                    self.assertEqual(case["cellrc_sha256"],
                                     {p.name: hd.digest(p) for p in check_cells.CELLRC})
                else:
                    self.assertNotIn("cellrc_sha256", case)
                    self.assertEqual(case["period_ps"], PERIOD[trial][corner])
                    self.assertEqual(case["step_ps"], STEPS[corner])
                    self.assertEqual((case["supply_v"], case["temperature_c"]), run.CORNERS[corner][:2])
                self.assertEqual(case["checks"]["result"], 240)
                self.assertEqual(sum(case["checks"].values()), route["clock_sinks"]*6)
                if trial == "compact_cut15" or path.stem in EXTRACTED:
                    self.assertFalse(case["errors"] or case["q_event_errors"])
                else:
                    self.assertTrue(case["errors"] and case["q_event_errors"])
                self.assertEqual(case["words"], analog("tile") + [analog("tile")[-1]])
                self.assertEqual(case["rises_ps"], [200 + j*case["period_ps"] for j in range(8)])
                self.assertEqual(len(case["root_intervals_pj"]), 8)
                self.assertAlmostEqual(sum(case["root_intervals_pj"])+case["before_first_edge_pj"],
                                       case["supply_energy_pj"], delta=5e-6)
                self.assertAlmostEqual(case["supply_charge_pc"]*case["supply_v"],
                                       case["supply_energy_pj"], delta=2e-6)
                if path.stem.endswith("_split"):
                    self.assertEqual(case["row_stress"], [
                        dict(delta_mv=v, cells=476, nfets=1916) for v in (25, -25)])
                else:
                    self.assertNotIn("row_stress", case)
                for j, (word, row) in enumerate(zip(case["words"], case["results"], strict=True)):
                    self.assertEqual(row["expected"], run.graph.reference("tile", word))
                    self.assertEqual(row["launch"], j)
                    if row["actual"] is not None:
                        self.assertEqual(row["q_bad_bits"], (row["actual"] ^ row["expected"]).bit_count())
                    else:
                        self.assertGreater(row["q_unknown_mask"], 0)
                    if row["actual"] != row["expected"]:
                        self.assertIn(j, [x["launch"] for x in case["errors"]])

    def test_port_order(self):
        self.assertEqual([signal(f"{name}[{i}]") for name in ("rows", "cols") for i in range(32)],
                         [f"d{i}" for i in range(64)])
        self.assertEqual(signal("sums[39]"), "q39")
        self.assertEqual(signal("d00_n112"), "d00_n112")

    def test_only_arithmetic_nmos_shift(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "models.spice"
            cells = ARITHMETIC | {"clkbuf_4", "dfxtp_1", "dlygate4sd3_1"}
            path.write_text("".join(
                f".subckt {name} a b\nM0 a b 0 0 sky130_fd_pr__nfet_01v8__model w=.65\n"
                "M1 a b v v sky130_fd_pr__pfet_01v8_hvt__model w=1\n.ends\n"
                for name in sorted(cells)))
            inventory = {f"d{r}0_{i}_": (kind, {}) for r in range(2) for i, kind in enumerate(sorted(cells))}
            stress, commands = split_commands(path, inventory)
            self.assertEqual([s["nfets"] for s in stress], [7, 7])
            self.assertEqual(len(commands), 28)
            for name, (kind, _) in inventory.items():
                value = "0.025" if name[1] == "0" else "-0.025"
                self.assertEqual(f"alter @m.x{name}.m0[delvto] = {value}" in commands, kind in ARITHMETIC)
                self.assertNotIn(f"print @m.x{name}.m1[delvto]", commands)

    def test_level_requires_both_samples_to_be_valid(self):
        time = [0, 5, 7, 8, 10]
        volts = [0, .4, 1.7, 1.8, 0]
        self.assertEqual(band(time, volts, 6, 1.8), (None, 6, 6))
        self.assertEqual(band(time, volts, 7.5, 1.8), (1, 7, 8))
        self.assertEqual(band(time, volts, 9, 1.8), (None, 9, 9))

    def test_ngspice_notes_inside_a_printed_offset(self):
        log = ("@m.xd11_97_.m9[delvto] = -2.5000Note: Starting dynamic gmin stepping\n"
               "Note: Dynamic gmin stepping completed\n0e-02\n")
        self.assertEqual(shift_readbacks(log), [("@m.xd11_97_.m9[delvto]", "-2.50000e-02")])

    def test_charge_splits_at_interpolated_edges(self):
        result = energy([0, 1, 4], [0, -1, -4], 2, [1, 2, 3])
        self.assertEqual(result, dict(supply_charge_pc=8, supply_energy_pj=16,
                                     before_first_edge_pj=1, root_intervals_pj=[3, 5, 7]))
