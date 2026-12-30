"""Check the measured tile and reject stale or incomplete qualification data."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.single_rail import tile_check, tile_evidence, tile_vectors
from surfing.single_rail.route import write_json
from surfing.single_rail.test_tile_check import fixture


class SplitRouteTest(unittest.TestCase):
    def test_archive_rebuilds_the_split_cut(self):
        route, parts, banks = tile_evidence.check_route(tile_evidence.SPLIT_ARCHIVE)
        self.assertEqual([bank["relays"] for bank in banks], [60, 40])
        self.assertEqual(parts["pulse"]["cells"], 100)
        self.assertEqual(route["cells"], 1156)
        self.assertEqual(route["nets"], 1224)
        self.assertEqual(route["sha256"]["design.spef"],
                         "5890ddd22355ecfaa746f6e4cdad83059245aca7c3f1387972e308756c614714")

    def test_lean_archive_is_not_the_split_cut(self):
        with TemporaryDirectory() as tmp:
            archive = Path(tmp) / tile_evidence.SPLIT_ARCHIVE.name
            archive.write_bytes(tile_evidence.ARCHIVE.read_bytes())
            with patch.object(tile_evidence, "SPLIT_ARCHIVE", archive):
                with self.assertRaisesRegex(ValueError, "source dot"):
                    tile_evidence.check_route(archive)

    def test_qualified_split_tile(self):
        split = tile_evidence.read(tile_evidence.SPLIT_REPORT)
        self.assertEqual(split["name"], tile_evidence.SPLIT_NAME)
        self.assertEqual(split["schedule"]["period_ps"], 1700)
        self.assertEqual(split["read_ps"], 3312.146)
        self.assertEqual(split["static"]["min_period_ps"], 2213)
        for role in tile_evidence.ROLES:
            self.assertEqual([stage["pulses"] for stage in split[role]["stages"]], [60, 40])
        split["challenge"]["stages"][0]["pulses"] = 64
        with self.assertRaisesRegex(ValueError, "challenge bank 0"):
            tile_evidence.validate(split)

    def test_faster_schedule_uses_three_traces_from_the_same_route(self):
        original = tile_evidence.read(tile_evidence.SPLIT_REPORT)
        faster = tile_evidence.read(tile_evidence.FOLDER / "tile_split_1550.json")
        self.assertEqual(faster["route"], original["route"])
        self.assertEqual(faster["schedule"]["period_ps"], 1550)
        self.assertEqual(faster["read_ps"], 3302.796)
        self.assertEqual(faster["fresh"]["occupied_periods"], 9)
        calibration = faster["schedule"]["calibration"]
        self.assertEqual(calibration["source_period_ps"], original["schedule"]["period_ps"])
        traces = calibration["traces"]
        self.assertEqual(set(traces), {"training", "fresh", "challenge"})
        for role, source in traces.items():
            self.assertEqual(source["samples_sha256"], original[role]["samples_sha256"])
            self.assertEqual(source["d_margins_ps"],
                             [stage["min_d_margin_ps"] for stage in original[role]["stages"]])


class QualificationTest(unittest.TestCase):
    def test_single_burst(self):
        # Use the synthetic pulse trace to exercise the report checks without
        # starting ngspice or relying on the measured operating point.
        vectors = tile_vectors.stimuli()["training"]
        words = [word for word, _ in vectors]
        meta, time, volts = fixture(words)
        burst = tile_check.audit(meta, time, volts)
        burst.update(input_words=[f"{word:016x}" for word in words],
                     observed_packed=[f"{tile_vectors.tile(word):010x}" for word in words],
                     corner="tt", supply_v=1.8, temperature_c=25, step_ps=5,
                     ngspice="ngspice-45.2", occupied_periods=len(words) - burst["occupied_start"],
                     samples_sha256="0" * 64, meta_sha256="1" * 64,
                     interconnect=dict(coupling_ff=1, ground_caps=1, coupling_caps=1, resistors=1),
                     sha256={name: "2" * 64 for name in
                             ("and.spice", "hd.spice", "models.spice", "pulse_relay.spice", "run.sp")})
        record = dict(training=burst, read_ps=burst["read_ps"], schedule=meta,
                      route=dict(cell_area_um2=meta["area_um2"], coupling_ff=1),
                      banks=[dict(relays=64), dict(relays=40)])
        tile_evidence._burst(record, "training", vectors)
        burst["stages"][1]["min_d_margin_ps"] = 29.999
        with self.assertRaisesRegex(ValueError, "data guard"):
            tile_evidence._burst(record, "training", vectors)

    def test_refuse_to_publish_partial_trial(self):
        with TemporaryDirectory() as tmp:
            trial = Path(tmp)
            for verdict in ("fail", "training", "partial"):
                with self.subTest(verdict=verdict):
                    write_json(trial / "results.json", {"verdict": verdict})
                    out = trial / "tile.json"
                    with self.assertRaisesRegex(ValueError, "qualified"):
                        tile_evidence.publish(trial, trial, trial, trial, trial, out)
                    self.assertFalse(out.exists())


class TileEvidenceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tile = tile_evidence.read()

    def test_whole_tile_rates(self):
        tile = self.tile
        period, route = tile["schedule"]["period_ps"], tile["route"]
        self.assertEqual([tile[role]["launches"] for role in tile_evidence.ROLES], [8, 12, 6, 6])
        self.assertEqual(tile["gtiles_s"], 1000 / period)
        self.assertEqual(tile["gtiles_s_mm2_cell"], 1e9 / (period * route["cell_area_um2"]))
        self.assertEqual(tile["gtiles_s_mm2"], 1e9 / (period * route["core_area_um2"]))
        self.assertAlmostEqual(tile["fresh"]["occupied_mw"],
                               1000 * tile["fresh"]["occupied_pj"] / period, places=6)

    def test_bad_bursts(self):
        for change in (
                {"verdict": "fail"}, {"errors": {"reset": 1}}, {"fixed_read": False},
                {"read_ps": self.tile["read_ps"] + 1}, {"margin_ps": [19.999, 80]},
                {"period_ps": self.tile["schedule"]["period_ps"] - 1},
                {"observed_packed": ["0000000000"]}, {"occupied_mw": 0}):
            with self.subTest(change=change):
                record = deepcopy(self.tile)
                record["holdout"].update(change)
                with self.assertRaisesRegex(ValueError, "holdout"):
                    tile_evidence.validate(record)

    def test_wrong_arithmetic_even_with_matching_reports(self):
        record = deepcopy(self.tile)
        for name in ("expected_words", "observed_words"):
            record["fresh"][name][0][3] += 1
        with self.assertRaisesRegex(ValueError, "arithmetic"):
            tile_evidence.validate(record)

    def test_split_label_cannot_qualify_a_lean_route(self):
        record = dict(self.tile, name=tile_evidence.SPLIT_NAME)
        with self.assertRaisesRegex(ValueError, "archive changed"):
            tile_evidence.validate(record)

    def test_guard_applies_to_both_banks(self):
        for bank in range(2):
            record = deepcopy(self.tile)
            record["challenge"]["stages"][bank]["min_d_margin_ps"] = 29.999
            with self.assertRaisesRegex(ValueError, "data guard"):
                tile_evidence.validate(record)

    def test_missing_holdout_or_changed_hashes(self):
        record = deepcopy(self.tile)
        del record["holdout"]
        with self.assertRaisesRegex(ValueError, "incomplete"):
            tile_evidence.validate(record)
        for key in ("archive_sha256", "samples_sha256", "mapped.v", "design.spef"):
            with self.subTest(key=key):
                record = deepcopy(self.tile)
                target = {"archive_sha256": record, "samples_sha256": record["fresh"],
                          "mapped.v": record["proof"]["sha256"],
                          "design.spef": record["route"]["sha256"]}[key]
                target[key] = "0" * 64
                with self.assertRaises(ValueError):
                    tile_evidence.validate(record)

