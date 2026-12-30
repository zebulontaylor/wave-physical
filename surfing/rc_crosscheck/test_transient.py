"""Check observed net aliases and the common transient thresholds."""

from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.rc_crosscheck.compare import BUILD, HERE, sources
from surfing.rc_crosscheck.challenge import generate, tile_words, words
from surfing.rc_crosscheck.measure import alias_signals, troughs
from surfing.rc_crosscheck.shared import centers
from surfing.rc_crosscheck.transient import VIEWS, prepare
from surfing.tile.run import graph
from surfing.tile.trace import edges


class Samples(unittest.TestCase):
    def test_sample_window_on_read_grid(self):
        self.assertEqual(list(centers(1940., 1980.)), [1960])
        self.assertEqual(list(centers(1942.5, 1987.5)), [])
        self.assertEqual(list(centers(1942.5, 2002.5)), [1970, 1980])

    def test_alias_one_voltage_per_conductor(self):
        graph = dict(nets={"n0":{"xtx0:f0":"output","xg0:af":"input","xg1:bf":"input"},
                           "p0_1_l0":{"xp0_1_l0:out":"output","xg1:fast":"input"}},
                     ports={}, branches={"f1":["p0_1_l0", "xg1:fast"]})
        values = {"n0":[0., 1.], "p0_1_l0":[0., 2.]}
        pins = alias_signals(graph, values)
        self.assertIs(pins["pin_xg0_af"], pins["n0"])
        self.assertIs(pins["pin_xg1_bf"], pins["n0"])
        self.assertIs(pins["f1"], pins["p0_1_l0"])
        with self.assertRaisesRegex(ValueError, "missing"):
            alias_signals(graph, {"n0":values["n0"]})

    def test_common_trough_needs_simultaneous_low_samples(self):
        time = list(range(10))
        pair = ("t1", "n1")
        for v, count in ((.05, 1), (.25, 0)):
            signals = {"t1":[0, 1.8, 1.8, .3, .21, v, 0, 0, 0, 0],
                       "n1":[0, 0, 0, 0, 0, .04, .21, 1.8, 1.8, 0]}
            traces = {n:edges(time, values, .9) for n, values in signals.items()}
            row, = troughs(time, signals, traces, pair, 1.8)
            self.assertEqual(row["below_threshold_samples"], count)
            self.assertEqual(row["margin_mv"] > 0, count == 1)


@unittest.skipUnless((BUILD/"assembly/pack134/flat.inc").is_file(), "needs assembled dot")
class Decks(unittest.TestCase):
    def test_no_cell_or_wire_duplication(self):
        flat = prepare("pack134", "flat")
        composed = prepare("pack134", "composed")
        self.assertEqual(flat["annotation"]["waveform_sha256"],
                         composed["annotation"]["waveform_sha256"])
        self.assertEqual(flat["cell_files"].keys(), {"flat.inc"})
        self.assertEqual(composed["cell_files"].keys(), {"tight.spice", "narrow.spice"})
        for d, cells, wires in ((flat, 0, 0), (composed, 387, 10499)):
            lines = d["deck"].splitlines()
            self.assertEqual(sum(row.startswith("X") for row in lines), cells)
            witness = json.loads((HERE/"tt640"/(d["annotation"]["view"]+".json")).read_text())
            self.assertEqual(sha256(d["deck"].encode()).hexdigest(), witness["deck_sha256"])
            self.assertEqual(sum(row.startswith("Crc") for row in lines), wires)
            self.assertFalse(any(row.startswith(("R", "Cpad", "Cwire")) for row in lines))
            self.assertEqual(sum(row.startswith("Cq") for row in lines), 10)
        self.assertIn('.include "flat.inc"', flat["deck"])
        self.assertNotIn('.include "flat.inc"', composed["deck"])


class Transfer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runs = {v:json.loads((HERE/"tt640"/(v+".json")).read_text())
                    for v in (*VIEWS, "distributed")}
        cls.ref = json.loads(sources("pack134")[0].read_text())

    def test_reference_and_conditions(self):
        for key in ("quality", "fixed_trials", "errors", "samples_sha256", "deck_sha256",
                    "common_q_bands_ps", "data_extrema"):
            self.assertEqual(self.runs["distributed"][key], self.ref[key])
        for row in self.runs.values():
            for key in ("supply_v", "temperature_c", "step_ps", "ramp_ps", "source", "data_offset_ps",
                        "fixed_read_ps", "corner", "ngspice"):
                self.assertEqual(row[key], self.ref[key])
            self.assertEqual(row["includes_sha256"]["models.spice"],
                             self.ref["includes_sha256"]["models.spice"])
            self.assertEqual(row["annotation"]["graph_sha256"], self.ref["annotation"]["graph_sha256"])
        flat, composed = self.runs["flat"], self.runs["composed"]
        export = json.loads(sources("pack134")[1].read_text())
        self.assertEqual(flat["annotation"]["waveform_sha256"], composed["annotation"]["waveform_sha256"])
        self.assertEqual(flat["includes_sha256"]["flat.inc"], export["sha256"]["flat.inc"])
        self.assertEqual(flat["annotation"]["flat_caps"], 37197)
        self.assertEqual(composed["annotation"]["composed_wire_caps"], 10499)
        for v in VIEWS:
            row = self.runs[v]
            self.assertEqual(row["annotation"]["wire_resistors"], 0)
            self.assertEqual(row["annotation"]["reference_deck_sha256"], self.ref["deck_sha256"])
            self.assertEqual(row["pair139"]["n139"], row["pair139"]["pin_xg188_bf"])

    def test_sampled_pulses(self):
        groups = dict(taps=12, timing=274, transmitters=64, gates=242, logic_inputs=534,
                      receiver_inputs=10)
        for row in self.runs.values():
            for label, count in groups.items():
                bank = row["quality"][label]
                self.assertEqual(bank["groups"], count)
                self.assertEqual(bank["expected_rises"], 6*count)
                self.assertEqual(bank["observed_rises"], bank["expected_rises"])
                self.assertEqual(bank["incomplete_groups"], 0)
            self.assertEqual(len(row["pair139"]["n139"]), 5)
            self.assertEqual([r["delay_ps"] for r in row["fixed_trials"]], [1900, 1920, 1940])
            self.assertEqual(row["verdict"] == "pass", not row["errors"])

    def test_reset_fails_despite_correct_sums(self):
        for row in self.runs.values():
            self.assertEqual(row["fixed_trials"], self.ref["fixed_trials"])
            self.assertIn(1920, row["guarded_read_ps"])
            self.assertEqual(row["errors"], {"data_overlap":1, "sink_overlap":2})
            for gaps in row["pair139"].values():
                self.assertEqual([g["after_event"] for g in gaps if not g["below_threshold_samples"]],
                                 [0, 2, 3, 4])
                self.assertEqual(max(gaps, key=lambda g:g["trough_v"])["after_event"], 3)
        self.assertEqual(self.runs["composed"]["common_q_bands_ps"], self.ref["common_q_bands_ps"])
        self.assertEqual(self.runs["flat"]["common_q_bands_ps"], [[1867.5, 2062.5]])
        self.assertAlmostEqual(self.runs["flat"]["edges"]["f100"]["peak_v"][2], 1.63505)


class Folded(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ref = json.loads(sources("folded")[0].read_text())
        cls.flat = json.loads((HERE/"tt640/folded_flat.json").read_text())

    def test_same_inputs_and_layout(self):
        ref, flat = self.ref, self.flat
        self.assertFalse(ref["annotation"]["preview"])
        for key in ("source", "data_offset_ps", "ramp_ps", "step_ps", "supply_v",
                    "temperature_c", "ngspice", "fixed_read_ps", "corner"):
            self.assertEqual(ref[key], flat[key])
        self.assertEqual(ref["includes_sha256"]["models.spice"],
                         flat["includes_sha256"]["models.spice"])
        export = json.loads(sources("folded")[1].read_text())
        self.assertEqual(flat["includes_sha256"]["flat.inc"], export["sha256"]["flat.inc"])
        self.assertEqual(flat["annotation"]["flat_caps"], sum(export["cards"][k]
                         for k in ("coupling", "supply")))
        self.assertEqual(flat["annotation"]["graph_sha256"], ref["annotation"]["graph_sha256"])
        self.assertEqual(flat["annotation"]["wire_resistors"], 0)
        self.assertEqual(flat["annotation"]["reference_deck_sha256"], ref["deck_sha256"])

    @unittest.skipUnless((BUILD/"assembly/folded/flat.inc").is_file(), "needs folded assembly")
    def test_flat_deck(self):
        d = prepare("folded", "flat")
        self.assertEqual(sha256(d["deck"].encode()).hexdigest(), self.flat["deck_sha256"])

    def test_q_and_pulses_are_separate(self):
        self.assertEqual(self.ref["verdict"], "pass")
        self.assertEqual(self.flat["errors"], dict(data_overlap=1, sink_overlap=2,
                                                  fast_runt=8, fixed_read=1))
        early, center, late = self.flat["fixed_trials"]
        self.assertEqual([r["bad_bits"] for r in (early, center, late)], [1, 0, 0])
        self.assertEqual(early["reads"][4]["unknown"], "0x100")
        self.assertIn(1940, self.flat["guarded_read_ps"])
        self.assertEqual([g["after_event"] for g in self.flat["worst_pair"]
                          if not g["below_threshold_samples"]], [2])
        self.assertEqual(self.flat["data_extrema"]["highest_trough"]["pair"], ["t92", "n92"])
        self.assertEqual(len(self.flat["weak_peaks"]), 8)
        self.assertEqual(set(self.flat["weak_peaks"].values()), {1.61937})

    def test_two_capture_centers(self):
        for trial, name in (("tt680", "folded_flat"), ("carry680", "folded_carry_flat")):
            with self.subTest(trial=trial):
                ref = json.loads(sources("folded")[0].with_name(f"routed_{trial}.json").read_text())
                flat = json.loads((HERE/f"tt680/{name}.json").read_text())
                self.assertEqual(ref["deck_sha256"], flat["annotation"]["reference_deck_sha256"])
                self.assertEqual(flat["includes_sha256"], self.flat["includes_sha256"])
                self.assertEqual(flat["source"], ref["source"])
                self.assertEqual(flat["source"]["period_ps"], 680)
                self.assertEqual(flat["fixed_read_ps"], 1960)
                self.assertEqual(flat["alternate_read_ps"], 1950)
                for record in (ref, flat):
                    for field, center in (("fixed_trials", 1960), ("alternate_trials", 1950)):
                        self.assertEqual([r["delay_ps"] for r in record[field]],
                                         [center-20, center, center+20])
                    bands = record["per_bit_q_bands_ps"]
                    self.assertEqual(len(bands), 10)
                    self.assertTrue(all(len(b) == 1 for b in bands.values()))
                    self.assertEqual(record["common_q_bands_ps"], [[max(b[0][0] for b in bands.values()),
                                                                  min(b[0][1] for b in bands.values())]])
                    self.assertEqual(record["verdict"] == "pass", not record["errors"])
                self.assertTrue(ref["alternate_guarded"])
                self.assertEqual(flat["alternate_guarded"], trial == "tt680")
                self.assertEqual(flat["errors"], {} if trial == "tt680" else {"fixed_read":1})

    def test_four_recordings_share_read(self):
        shared = json.loads((HERE/"tt680/shared.json").read_text())
        self.assertEqual(shared["common_band_ps"], [1952.5, 2042.5])
        self.assertEqual(shared["shared_centers_ps"], [1980, 1990, 2000, 2010, 2020])
        self.assertEqual(shared["largest_margin_center_ps"], 2000)
        self.assertEqual(shared["residual_margin_ps"]["2000"], 22.5)
        self.assertEqual(len(shared["checks"]), 4)
        for row in shared["checks"].values():
            self.assertFalse(row["errors_except_fixed_read"])
            self.assertIn(2000, row["guarded_centers_ps"])

    def test_disjoint_inputs(self):
        self.assertEqual(list(generate()), words())
        archived = json.loads((HERE/"tt680/protocol.json").read_text())
        self.assertEqual([int(h, 16) for h in archived["unsigned_hex"]], words())
        self.assertEqual(archived["challenge_sha256"], sha256((HERE/"challenge.py").read_bytes()).hexdigest())
        base = sources("folded")[0]
        previous = [w for trial in ("tt680", "carry680") for w in
                    json.loads(base.with_name(f"routed_{trial}.json").read_text())["source"]["words"]]
        def operands(values):
            return {(w >> k) & 65535 for w in values for k in (0, 16)}
        self.assertTrue(operands(previous).isdisjoint(operands(words())))
        self.assertEqual(len(operands(words())), 16)
        self.assertTrue(all(len({(w >> i) & 1 for w in words()}) == 2 for i in range(32)))
        expected = [272, 511, 512, 220, 125, 512, 511, 200]
        self.assertEqual(archived["expected"], expected)
        self.assertEqual([graph.reference("dot4", w) for w in words()], expected)
        self.assertEqual([graph.reference("tile", w) & 1023 for w in tile_words()], expected)
        self.assertEqual([graph.reference("tile", w) >> 30 for w in tile_words()],
                         expected[3:]+expected[:3])

    def test_frozen_challenge(self):
        spec = json.loads((HERE/"tt680/protocol.json").read_text())
        for view in ("distributed", "flat"):
            result = json.loads((HERE/f"tt680/challenge_{view}.json").read_text())
            self.assertEqual(result["challenge_sha256"], spec["challenge_sha256"])
            self.assertEqual(result["deck_sha256"], spec["deck_sha256"][view])
            self.assertEqual(result["source"]["words"], words())
            self.assertEqual(result["source"]["period_ps"], spec["period_ps"])
            self.assertEqual(result["fixed_read_ps"], spec["read_ps"])
            self.assertIn(2000, result["guarded_read_ps"])
            self.assertEqual([t["delay_ps"] for t in result["fixed_trials"]], [1980,2000,2020])
            self.assertEqual([t["bad_bits"] for t in result["fixed_trials"]], [0,0,0])
            self.assertGreater(min(result["old_arithmetic_during_tx"]), 0)
            self.assertGreater(min(result["min_setup_ps"], result["min_hold_ps"]), 0)
            self.assertEqual(result["errors"], dict(data_runt=1, sink_runt=2))
            self.assertEqual(set(result["weak_peaks"]), {"n216","pin_xg233_bf","pin_xg234_bf"})
            self.assertEqual(result["quality"]["gates"]["min_peak"]["pulse_index"], 6)
