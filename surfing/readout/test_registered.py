"""Check register pin maps, threshold tables and the generated tile interface."""

from collections import Counter
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.readout import registered, reg_tile, liberty, routed, replay


class LimitsTest(unittest.TestCase):
    def test_original_bounds(self):
        self.assertEqual(liberty.capture([10, 80], [10, 40]), routed.capture())
        self.assertEqual(liberty.constraints("dlxtn_1", 50, 55, 55), dict(setup=167, hold=0, low=203))
        self.assertEqual(liberty.ceiling([10, 40.001]), 45)
        with self.assertRaisesRegex(ValueError, "outside"):
            liberty.ceiling([9.999, 31.2])
        with self.assertRaisesRegex(ValueError, "outside"):
            liberty.capture([10, 503], [10, 20])

    def test_pin_limits(self):
        row = json.loads((replay.HERE / "tight.json").read_bytes())
        limits = liberty.launch(row["input"])
        self.assertTrue(limits["passed"])
        self.assertEqual(limits["slack_ps"]["tx_post"], 10.518)
        self.assertEqual(limits["budget_ps"]["low"], 215)


class TerminalTest(unittest.TestCase):
    def test_launch_and_capture(self):
        lines, clocks = reg_tile.interface()
        self.assertEqual(len(lines), len({line.split()[0].lower() for line in lines}))
        self.assertEqual(
            Counter(line.split()[-1] for line in lines),
            dict(clkbuf_4=28, clkinv_4=128, bufinv_16=64, dlxtn_1=64, dfxtp_1=40),
        )
        self.assertEqual(Counter(reg_tile.arm(i) for i in range(64)), {i: 8 for i in range(8)})
        self.assertEqual(len(clocks), 40)
        names = {line.split()[0].lower(): line.split() for line in lines}
        for i, pin in enumerate(clocks):
            self.assertEqual(names[f"xout{i}"][1:3], [pin, f"q{i}"])
            self.assertEqual(names[f"xout{i}"][-2], f"out{i}")
        for i in range(64):
            self.assertEqual(names[f"xinv{i}"][1], f"ext{i}")
            self.assertEqual(names[f"xl{i}"][1], f"neg{i}")
            self.assertEqual(names[f"xboost{i}"][1], f"lat{i}")

    def test_distinct_sink_nodes(self):
        g = dict(
            ports=dict(d="input", clk="input", q="output"),
            branches={},
            cells={"xl0": ["dlxtn_1", {"D": "d", "GATE_N": "clk", "Q": "q"}]},
            physical_kinds={"xl0": "sky130_fd_sc_hd__dlxtn_1"},
            nets=dict(
                d={"d": "output", "xl0:D": "input"},
                clk={"clk": "output", "xl0:GATE_N": "input"},
                q={"q": "input", "xl0:Q": "output"},
            ),
        )
        line = "Xl0 d clk 0 0 vdd vdd q dlxtn_1"
        names, out = registered.terminals(g, dict(xl0=line))
        self.assertEqual(len(names), 6)
        self.assertEqual(out, ["Xl0 pin_xl0_d pin_xl0_gate_n 0 0 vdd vdd pin_xl0_q dlxtn_1"])
        with self.assertRaisesRegex(ValueError, "logical node"):
            registered.terminals(g, dict(xl0=line.replace("d clk", "clk d")))


class RegisteredEvidence(unittest.TestCase):
    def test_dot_phase(self):
        early = registered.verify("registered-dot-early")
        final = registered.verify("registered-dot")
        self.assertEqual(early["annotation"], final["annotation"])
        self.assertEqual(early["errors"], {"launch": "negative input margin"})
        self.assertEqual(early["launch"]["slack_ps"]["tx_post"], -17.992)
        self.assertTrue(final["passed"])
        self.assertEqual(final["interface"]["supplied_input_ps"], [-103, 473])
        self.assertEqual(final["output"]["common_ps"], [2642.5, 2935.5])
        self.assertEqual(final["output"]["read_ps"], 2720)
        self.assertEqual(final["output"]["margin_ps"]["hold"], 6.626)
        self.assertEqual(final["annotation"]["clock"]["sinks"], 8)
        self.assertEqual(final["annotation"]["connected_pins"], 2576)
        self.assertEqual(final["half_supply"]["ordered_driver_pulses"], 2754)

    def test_changed_port_or_bank(self):
        from copy import deepcopy

        row = registered.verify("registered-dot")
        payload = (replay.HERE / "registered-dot-pins.json").read_bytes()
        for key, field in (
            ("interface", "output_load_ff"),
            ("source", "period_ps"),
            ("annotation", "connected_pins"),
            ("output", "read_ps"),
        ):
            other = deepcopy(row)
            other[key][field] += 1
            with self.subTest(section=key), self.assertRaises(ValueError):
                registered.validate(other, payload)
        with self.assertRaisesRegex(ValueError, "bench"):
            registered.validate(row, (replay.HERE / "registered-dot-early-pins.json").read_bytes())
        row["output"]["margin_ps"]["hold"] += 1
        with self.assertRaisesRegex(ValueError, "timing"):
            registered.validate(row, payload)

    def test_wrong_clock_cap_or_pulse(self):
        row = registered.verify("registered-dot")
        payload = (replay.HERE / "registered-dot-pins.json").read_bytes()
        row["annotation"]["clock"]["total_with_pins_ff"] += 1
        with self.assertRaisesRegex(ValueError, "clock load"):
            registered.validate(row, payload)
        row = registered.verify("registered-dot")
        row["quality"]["logic_inputs"]["max_reset"]["volts"] = 0.18
        with self.assertRaisesRegex(ValueError, "reset"):
            registered.validate(row, payload)

    def test_failed_bank_counts_weak_bits(self):
        d = registered.readout(
            dict(
                name="dot4",
                pins={},
                capture_q=[f"out{i}" for i in range(10)],
                source=dict(words=[0] * 9, rise_ps=200, period_ps=640),
            )
        )
        time = list(range(0, 8001, 10))
        signals = {name: [0] * len(time) for name in d["capture_q"]}
        # Last bit at the third registered read never reaches a valid rail.
        when = (200 + 2 * 640 + 2720) // 10
        signals["out9"][when] = 0.9
        failed = registered.failed_output(d, time, signals)
        self.assertEqual(failed["bad_bits"], 1)
        self.assertEqual(failed["samples"][2]["unknown"], "0x200")

    def test_launch_probes(self):
        from surfing.readout import probe

        for name, phase, cells in (("dot", -135, 158), ("tile", -150, 432)):
            row = registered.read(replay.HERE / f"probe-{name}.json")
            route = registered.read(replay.HERE.parent / "registered_route" / (row["route"] + ".json"))
            self.assertEqual(route["route"]["sha256"]["routed.spef"], row["spef_sha256"])
            self.assertEqual(row["phase_ps"], phase)
            self.assertEqual(row["selected"], cells)
            self.assertEqual(row["launch"], liberty.launch(row["observed"]))
            self.assertTrue(row["launch"]["passed"])
        for instance in ("xtx127", "xinv63", "xspine2", "xk3_sp0", "xb1_0", "xp1_0_l0"):
            self.assertTrue(probe.selected(instance))
        for instance in ("xout0", "xrx17", "xg100", "xp1_4_l1"):
            self.assertFalse(probe.selected(instance))

    def test_clock_insertion_shifts_all_reads(self):
        d = dict(pins={}, capture_q=["out0"], source=dict(period_ps=640))
        self.assertEqual(registered.readout(d)["read_delay_ps"], 800)
        self.assertEqual(registered.readout(dict(d, insertion_ps=211))["read_delay_ps"], 1011)

    def test_full_tile_hold(self):
        row = registered.verify("registered-tile-640")
        self.assertEqual(row["errors"], {"capture": "negative capture margin"})
        self.assertEqual(row["output"]["margin_ps"]["hold"], -19.632)
        self.assertEqual(row["output"]["bits"][30]["hold_ps"], 18.368)
        self.assertEqual(row["output"]["capture"][5]["hold_ps"], 18.368)
        self.assertEqual(row["half_supply"]["ordered_driver_pulses"], 11016)
        self.assertEqual(row["annotation"]["external_ports"], 106)
        self.assertEqual(row["annotation"]["connected_pins"], 9840)
        self.assertEqual(row["output"]["common_ps"], [2662.5, 2950.5])

    def test_split_clock(self):
        from surfing.readout import split

        single, clocks = reg_tile.interface(split=True)
        self.assertEqual(clocks, reg_tile.interface()[1])
        cells = {line.split()[0]: line.split() for line in single}
        self.assertEqual(len(cells), 328)
        for k in range(4):
            self.assertEqual(cells[f"Xk{k}_cap0_0b"][1], f"k{k}_caproot0")
            self.assertEqual(cells[f"Xk{k}_cap0_1b"][1], f"k{k}_caproot3")
            self.assertEqual(cells[f"Xk{k}_caproot3"][1], "clk")
        archive = registered.read(replay.HERE / "split.json")
        self.assertEqual(archive["deck_sha256"], replay.digest(split.deck().encode()))
        self.assertEqual(
            [(row["branches"], row["wire_ff"]) for row in archive["rows"]], list(split.CASES)
        )
        old = min(row["delay_ps"][0] for row in archive["rows"] if row["branches"] == 2)
        new = max(row["delay_ps"][1] for row in archive["rows"] if row["branches"] == 1)
        self.assertGreater(old - new, 33)

    def test_stress_uses_unmodified_words(self):
        seq = registered.operands("tile", True)
        self.assertEqual(len(seq), 9)
        self.assertEqual(seq[0], 0x87E7F7A8B5E0E053)
        self.assertEqual(seq[-3:], [1 << 58, 1 << 59, 1 << 60])
        with self.assertRaisesRegex(ValueError, "transfer vectors"):
            registered.operands("dot4", True)

    def test_tile_retime(self):
        row = registered.verify("registered-tile")
        early = registered.verify("registered-tile-640")
        self.assertEqual(row["annotation"], early["annotation"])
        self.assertTrue(row["passed"])
        self.assertEqual(row["source"]["period_ps"], 624)
        self.assertEqual(row["output"]["margin_ps"]["hold"], 8.241)
        self.assertEqual(row["output"]["common_ps"], [2613.5, 2886.5])
        self.assertEqual(row["output"]["read_ps"], 2656)
        self.assertEqual(row["tx"]["changes"], 328)
        self.assertEqual(row["quality"]["logic_inputs"]["observed_rises"], 19224)

    def test_extra_tail_clock(self):
        row = registered.verify("registered-tile")
        evidence = registered.read(replay.HERE / "registered-tile-pins.json")
        d = registered.readout(
            dict(
                name="tile",
                pins={},
                source=row["source"],
                high_ps=row["high_ps"],
                capture_q=[f"out{i}" for i in range(40)],
                capture_clocks=[f"pin_xout{i}_clk" for i in range(40)],
            )
        )
        d["capture_budget"] = row["output"]["budget_ps"]
        bank = registered.connected.read_bank(d, evidence, useful=5)
        self.assertEqual([y["launch"] for y in bank["capture"]], [None] * 3 + list(range(5)) + [None])
        self.assertEqual(bank["capture"][-1]["word"], bank["capture"][-2]["word"])
        with self.assertRaisesRegex(ValueError, "hold"):
            registered.connected.read_bank(d, evidence, useful=4)
        with self.assertRaisesRegex(ValueError, "drain"):
            registered.connected.read_bank(d, evidence, drain=2, useful=8)

    def test_split_loads(self):
        from surfing.readout import split
        from surfing.registered_pvt import limits

        cells, clocks = reg_tile.interface(split=True, spares=True)
        ordinary = reg_tile.interface(split=True)
        self.assertEqual(len(cells), len(ordinary[0]) + 24)
        self.assertEqual(clocks, ordinary[1])
        loads = [row.split() for row in cells if row.endswith(" clkinv_2")]
        self.assertEqual(len(loads), 24)
        self.assertEqual({row[1] for row in loads}, set(clocks))
        self.assertEqual(len({row[-2] for row in loads}), 24)
        fixtures = registered.read(replay.HERE / "split-pvt.json")
        self.assertEqual(len(fixtures), 6)
        for record in fixtures.values():
            c, loaded = record["corner"], record["loaded"]
            with self.subTest(corner=c, loaded=loaded):
                self.assertEqual(record["deck_sha256"], replay.digest(split.deck(c, loaded).encode()))
                period, high, step = split.PHASES[c]
                self.assertEqual(
                    (record["period_ps"], record["high_ps"], record["step_ps"]), (period, high, step)
                )
                branches = [x for x in record["rows"] if x["branches"] == 1]
                slew = [min(x["slew_ps"][0] for x in branches), max(x["slew_ps"][1] for x in branches)]
                if c == "ff" and not loaded:
                    self.assertLess(slew[0], 10)
                    continue
                for edge, key in (("rise", "high_ps"), ("fall", "low_ps")):
                    bound = limits.pulse(limits.tables(c)["dfxtp_1"], edge, slew, period)
                    self.assertGreater(min(x[key][0] for x in branches), bound)

    def test_explicit_holdout(self):
        row = registered.verify("registered-tile")
        payload = (replay.HERE / "registered-tile-pins.json").read_bytes()
        vectors = row["source"]["words"][:-3]
        self.assertEqual(registered.validate(row, payload, vectors=vectors), row)
        with self.assertRaisesRegex(ValueError, "wrong registered"):
            registered.validate(row, payload, vectors=vectors[::-1])
        with self.assertRaisesRegex(ValueError, "unsigned"):
            registered.operands("tile", vectors=[1 << 64])
        with self.assertRaisesRegex(ValueError, "explicit"):
            registered.operands("tile", stress=True, vectors=vectors)

    def test_registered_read_guard(self):
        bank = dict(passed=True, common_ps=[100, 140], read_ps=120)
        self.assertIsNone(registered.capture_failure(bank))
        for edge in (119.999, 120.001):
            with self.subTest(read=edge):
                self.assertIn("20 ps", registered.capture_failure(dict(bank, read_ps=edge)))
        self.assertEqual(registered.capture_failure(dict(bank, passed=False)), "negative capture margin")

    def test_transfer_reset_witness(self):
        from surfing.readout import stress

        time = list(range(9))
        rails = {
            "t331": [0, 1.8, 1.8, 0.4, 0.1, 0, 0, 0, 0],
            "n331": [0, 0, 0, 0, 0.12, 0.22, 1.8, 1.8, 0],
        }
        record = stress.witness(time, rails)
        self.assertEqual(record["gaps"], [dict(after=0, time_ps=4, volts=[0.1, 0.12])])
        rails["n331"][2:6] = [1.8] * 4
        with self.assertRaisesRegex(ValueError, "overlapping"):
            stress.witness(time, rails)

    def test_stress_rejects_even_with_correct_output_words(self):
        from surfing.readout import stress

        row = registered.verify("registered-tile-stress")
        data = registered.read(replay.HERE / "registered-tile-stress-guards.json")
        self.assertFalse(row["passed"])
        self.assertTrue(row["output"]["passed"])
        self.assertEqual(row["errors"], {"data_overlap": 4, "sink_overlap": 8})
        self.assertEqual(
            stress.verify(row, data),
            dict(rail331_v=0.044355487, failed_gaps=dict(data_overlap=18, sink_overlap=36)),
        )
        original = data["recovery"].pop("n379")
        with self.assertRaisesRegex(ValueError, "failure count"):
            stress.verify(row, data)
        data["recovery"]["n379"] = original
        original["gaps"][6]["volts"][1] = 0.175
        with self.assertRaisesRegex(ValueError, "worst reset"):
            stress.verify(row, data)
        data["port_samples"][2][1]["unknown"] = "0x10"
        with self.assertRaisesRegex(ValueError, "incorrect registered"):
            stress.verify(row, data)
