"""Reject electrical, measurement and schedule mismatches without running SPICE."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from surfing.power_tile import measure, verify


class Pilot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case = "dot624"
        cls.folder = verify.EVIDENCE / cls.case
        cls.row, cls.power = verify.check_case(cls.folder, cls.case)
        cls.ref = verify.registered.verify("registered-dot")
        cls.pins = (cls.folder / "pins.json").read_bytes()
        cls.recovery = verify.read(cls.folder / "recovery.json")

    def rejects(self, row, payload=None, resets=None):
        with self.assertRaises(ValueError):
            verify.electrical(
                self.case, row, payload or self.pins, resets or self.recovery, self.ref, None
            )

    def test_correct_words_do_not_hide_reset_failure(self):
        self.assertTrue(self.row["output"]["passed"])
        self.assertEqual(self.row["errors"], {"data_overlap": 2, "sink_overlap": 6})
        self.rejects(dict(self.row, passed=True, errors={}))
        bad = deepcopy(self.recovery)
        del bad["pairs"]["n149"]
        self.rejects(self.row, resets=bad)

    def test_timing_comes_from_measured_pin_windows(self):
        fit = self.row["projection"]
        self.assertEqual(fit["proposed"], dict(cycles=2, period_ps=1095))
        self.assertEqual(fit["ranges"][1], dict(cycles=3, low_ps=607, high_ps=641))
        limits = fit["transition_bounds"]
        bad = measure.propose(dict(limits, start=[1400, 0, 3]))
        self.rejects(dict(self.row, projection=bad))
        self.assertIsNone(measure.propose(dict(limits, start=[50, 0, 3]))["proposed"])
        self.rejects(dict(self.row, cycles=2))

    def test_match_cell_map_route_and_load(self):
        for key in ("projected_area_um2", "libraries", "selection"):
            row = deepcopy(self.row)
            row["annotation"]["transfer"][key] = None
            self.rejects(row)
        wrong = dict(self.row["annotation"], spef_sha256="changed")
        self.rejects(dict(self.row, annotation=wrong))
        self.rejects(dict(self.row, interface=dict(self.row["interface"], output_load_ff=4)))

    def test_all_clock_pulses_and_output_words(self):
        row = deepcopy(self.row)
        row["quality"]["timing"]["observed_rises"] -= 1
        self.rejects(row)
        row = deepcopy(self.row)
        row["ports"]["samples"][2][0]["high"] = "0x1"
        self.rejects(row)
        data = json.loads(self.pins)
        data["windows"]["pin_xout0_d"][0][0] ^= 1
        payload = json.dumps(data).encode()
        self.rejects(dict(self.row, events_sha256=verify.replay.digest(payload)), payload=payload)

    def test_current_integrity(self):
        bad = dict(self.row, iv_sha256="changed")
        with self.assertRaises(ValueError):
            verify.energy.replay(self.folder, "current", bad)
        with TemporaryDirectory() as scratch:
            for name in (*verify.FILES, "recovery.json"):
                verify.copyfile(self.folder / name, Path(scratch) / name)
            power = verify.read(Path(scratch) / "power.json")
            power["integral"]["total_pj"] -= 1
            verify.write(Path(scratch) / "power.json", power)
            with self.assertRaises(ValueError):
                verify.check_case(Path(scratch), self.case)


class Tile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dot = verify.EVIDENCE / "dot624" / "results.json"
        cls.setting = dict(
            pilot_sha256=verify.run.digest(cls.dot), **verify.read(cls.dot)["projection"]["proposed"]
        )

    def test_matched_traffic_and_drains(self):
        folder = verify.EVIDENCE / "matched"
        row, supply = verify.check_case(folder, "matched", self.setting)
        self.assertTrue(row["passed"])
        self.assertEqual(row["source"]["words"][:-3], verify.registered.operands("tile"))
        self.assertEqual(row["half_supply"]["ordered_driver_pulses"], 11016)
        self.assertEqual(row["output"]["read_ps"], 3445)
        captures = row["output"]["capture"]
        self.assertEqual([r["launch"] for r in captures], [None, None, *range(6), None])
        self.assertEqual(captures[-1]["word"], captures[-2]["word"])
        self.assertEqual(supply["burst_pj_per_tile"], round(supply["total_pj"] / 6, 6))
        self.assertEqual(supply["occupied_pj_per_cycle"], 216.092877)
        with self.assertRaises(ValueError):
            verify.check_case(folder, "matched", dict(self.setting, period_ps=1090))

    def test_adverse_traffic_preserves_original_failure_and_new_recovery(self):
        result = verify.check()
        self.assertTrue(result["both_bursts_passed"])
        self.assertFalse(result["original_stress"]["passed"])
        self.assertEqual(
            result["original_stress"]["failed_gaps"], {"data_overlap": 18, "sink_overlap": 36}
        )
        self.assertEqual(result["original_stress"]["worst_gate"]["pin"], "n379")
        worst = result["worst_gap_on_replayed_pairs_v"]
        self.assertIn("n379", worst)
        self.assertIn("pin_xg409_cf", worst)
        self.assertLess(max(worst.values()), 0.18)
        case = result["cases"]["stress"]
        self.assertEqual(case["bits"], 360)
        self.assertEqual(case["bad_bits_per_shift"], [0, 0, 0])
        self.assertGreaterEqual(case["peak_min_v"], 1.62)
        self.assertLess(case["reset_max_v"], 0.18)

    def test_an_omitted_pair_or_reset_veto_invalidates_replay(self):
        folder = verify.EVIDENCE / "stress"
        row = verify.read(folder / "results.json")
        data = verify.read(folder / "recovery.json")
        data["pairs"]["n379"]["gaps"][6]["volts"][0] = 0.413808
        with self.assertRaises(ValueError):
            verify.recovery.check(row, data)
        del data["pairs"]["n379"]
        with self.assertRaises(ValueError):
            verify.recovery.check(row, data)
