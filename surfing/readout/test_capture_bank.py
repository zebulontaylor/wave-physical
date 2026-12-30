"""Check local readout timing and preserve the order of all words and bits."""

from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.readout import connected, measure, replay, verify


def load(name):
    return json.loads((replay.HERE / f"{name}.json").read_bytes())


class ReplayTest(unittest.TestCase):
    def test_both_banks(self):
        stream = load("fanout")
        for kind in verify.PHASE:
            with self.subTest(kind=kind):
                row = load(kind)
                info = verify.verify_replay(stream, row, kind)
                self.assertGreater(min(info["margin_ps"].values()), 0)
                start, end = row["measured"]["common_ps"]
                self.assertGreater(start + info["budget_ps"]["setup"], 1680)
                self.assertLess(start + info["budget_ps"]["setup"], end - info["budget_ps"]["hold"])

    def test_missing_rail(self):
        stream = load("fanout")
        pin = stream["outputs"][0][1]
        stream["rails"][pin] = [[0, 0], [5000000, 0]]
        with self.assertRaises(ValueError):
            verify.verify_replay(stream, load("one"), "one")

    def test_bank_is_selected_on_launch_parity(self):
        row = load("two")
        row["measured"]["capture"][1]["bank"] = 0
        with self.assertRaisesRegex(ValueError, "wrong capture"):
            verify.verify_replay(load("fanout"), row, "two")

    def test_different_clock_pulse(self):
        row = load("one")
        row["measured"]["low_ps"][0] = 246.999
        with self.assertRaisesRegex(ValueError, "margins"):
            verify.verify_replay(load("fanout"), row, "one")

    def test_at_limit(self):
        budget = measure.budgets("one")
        values = {key: [v, v] for key, v in budget.items()}
        self.assertEqual(set(measure.margins(budget, values).values()), {0})
        values["setup"][0] -= 0.001
        values["data_slew"][1] += 0.001
        slacks = measure.margins(budget, values)
        self.assertEqual((slacks["setup"], slacks["data_slew"]), (-0.001, -0.001))

    def test_one_root_and_complete_tail(self):
        d = connected.circuit()
        deck = d["deck"]
        self.assertEqual(d["capture_q"], [f"out{i}" for i in range(40)])
        self.assertEqual(deck.count("Vclk "), 1)
        self.assertEqual(deck.count(" dfxtp_1\n"), 40)
        self.assertEqual(deck.count(" dlxtn_1\n"), 64)
        self.assertEqual(len(set(d["capture_clocks"])), 24)
        self.assertEqual(len(replay.roots(d)), 9)
        words = d["source"]["words"]
        self.assertEqual(words[-3:], [words[5]] * 3)
        priced = connected.price(d)
        self.assertEqual(priced["counts"]["clkinv_4"], 112)
        self.assertEqual(priced["total_um2"], 54781.2896)


class TileTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.row = load("inset")
        cls.payload = (replay.HERE / "pins.json").read_bytes()
        cls.d = connected.circuit()

    def test_connected(self):
        bank = verify.verify_connected(self.row, self.payload)
        self.assertEqual(bank["rail_pulses"], 360)
        self.assertEqual([row["launch"] for row in bank["capture"]], [None] * 3 + list(range(6)))
        self.assertTrue(bank["common_ps"][0] < bank["read_ps"] < bank["common_ps"][1])

    def test_negative_guard_and_positive_half_supply_margin(self):
        bank = self.row["output"]
        self.assertFalse(self.row["passed"])
        self.assertLess(bank["margin_ps"]["setup"], 0)
        self.assertLess(bank["margin_ps"]["hold"], 0)
        self.assertGreater(min(bank["half_supply_margin_ps"].values()), 0)
        q9 = json.loads(self.payload)["windows"]["q9"]
        roots = replay.roots(self.d)
        earliest = (
            max(a - r for (_, a, b), r in zip(q9, roots, strict=True)) + bank["budget_ps"]["setup"]
        )
        latest = min(b - r for (_, a, b), r in zip(q9, roots, strict=True)) - bank["budget_ps"]["hold"]
        self.assertEqual((earliest, latest), (331.5, 324.5))
        self.assertGreater(earliest, latest)

    def test_shared_clock_design(self):
        d = connected.circuit("tail3_w095")
        cost = connected.price(d)
        self.assertEqual(cost["counts"], {"dlxtn_1": 64, "clkbuf_4": 20, "clkinv_4": 72, "dfxtp_1": 40})
        self.assertEqual(cost["total_um2"], 54891.3952)
        self.assertEqual(d["deck"].count("inv wn=0.95"), 96)
        self.assertEqual(d["deck"].count("Vclk "), 1)
        self.assertEqual(d["capture_q"], [f"out{i}" for i in range(40)])
        self.assertEqual(len(set(d["capture_clocks"])), 24)

    def test_clock_and_sample_identity(self):
        events = json.loads(self.payload)
        for name in ("clk", self.d["capture_clocks"][0]):
            bad = deepcopy(events)
            bad["half"][name]["rise_ps"].pop(2)
            with self.subTest(node=name), self.assertRaises(ValueError):
                connected.read_bank(self.d, bad)
        for key in ("out0", "q9"):
            bad = deepcopy(events)
            bad["windows"][key][4][0] ^= 1
            with self.subTest(node=key), self.assertRaises(ValueError):
                connected.read_bank(self.d, bad)

    def test_read_must_be_in_window(self):
        events = json.loads(self.payload)
        events["windows"]["out8"][4][1] = self.row["output"]["capture"][4]["read_ps"] + 1
        with self.assertRaisesRegex(ValueError, "bad D or Q"):
            connected.read_bank(self.d, events)


class RestoredTileTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.row = load("tail3")
        cls.payload = (replay.HERE / "tail3-pins.json").read_bytes()
        cls.fine = load("precision")

    def test_loaded_tile(self):
        bank = verify.verify_connected(self.row, self.payload)
        self.assertTrue(self.row["passed"])
        self.assertEqual(bank["rail_pulses"], 360)
        self.assertEqual([row["launch"] for row in bank["capture"]], [None] * 3 + list(range(6)))
        self.assertGreater(min(self.row["launch"]["slack_ps"].values()), 0)
        self.assertGreater(min(bank["margin_ps"].values()), 0)
        self.assertTrue(bank["common_ps"][0] < 2120 < bank["common_ps"][1])
        self.assertEqual(self.row["tail"]["data_pairs"], 1240)
        self.assertEqual(self.row["tail"]["timing_pins"], 1048)
        self.assertEqual(self.row["area"]["headroom_um2"], 13.6048)
        budgets = verify.parity(self.row)
        self.assertEqual(budgets, {"100 ps grid": 54905, "fine grid": 54561.84375})
        self.assertTrue(budgets["fine grid"] < self.row["area"]["total_um2"] < budgets["100 ps grid"])

    def test_fine_step(self):
        out = verify.precision.verify(self.row, json.loads(self.payload), self.fine)
        self.assertTrue(out["passed"])
        self.assertEqual(out["rail_pulses"], 90)
        self.assertGreater(min(out["margin_ps"].values()), 0)
        for ten, full in zip(out["capture"], self.row["output"]["capture"], strict=True):
            self.assertEqual(ten["word"], full["word"] & 1023)

    def test_fine_step_rejects_different_input(self):
        bad = deepcopy(self.fine)
        bad["stream"]["samples_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "wrong source"):
            verify.precision.verify(self.row, json.loads(self.payload), bad)

    def test_missing_handoff(self):
        bad = deepcopy(self.row)
        bad["overlap"][1]["old_arithmetic_high"] = 0
        with self.assertRaisesRegex(ValueError, "no overlapping waves"):
            verify.verify_connected(bad, self.payload)

    def test_stale_pin_timing(self):
        bad = json.loads(self.payload)
        bad["windows"]["q9"][4][1] += 1
        with self.assertRaisesRegex(ValueError, "changed pin measurements"):
            verify.verify_connected(self.row, json.dumps(bad, separators=(",", ":")).encode() + b"\n")
