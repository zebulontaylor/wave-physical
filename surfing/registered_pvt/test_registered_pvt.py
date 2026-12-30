"""Recompute guarded margins from the archived SKY130 measurements."""

from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import unittest

from surfing.readout import registered, replay
from surfing.registered_pvt import bench, limits, run, tile

PROBES = registered.read(bench.HERE / "probes.json")


class Constraints(unittest.TestCase):
    def test_tt_matches_registered(self):
        tt = limits.tables("tt")
        tt.pop("buffer_pin_ff")
        tt.pop("spare_pin_ff")
        self.assertEqual(tt, registered.read(replay.HERE / "registered-limits.json"))
        for stem in ("registered-tile", "registered-tile-640"):
            row = registered.verify(stem)
            events = registered.read(replay.HERE / (stem + "-pins.json"))
            rd = tile.receiver(dict(source=row["source"], high_ps=row["high_ps"], corner="tt",
                                    cycles=3, pins={}, name="tile",
                                    capture_q=[f"out{i}" for i in range(40)],
                                    capture_clocks=[f"pin_xout{i}_clk" for i in range(40)]))
            self.assertEqual(tile.capture(rd, events), row["output"])
            self.assertEqual(limits.launch("tt", row["input"], row["source"]["period_ps"]),
                             row["launch"])
            self.assertEqual(tile.pulse_errors(row, 1.8), {})

    def test_dff_reference_slews(self):
        for corner in bench.CORNERS:
            ref = limits.SOURCES[corner]
            budget = limits.capture(corner, [10, ref["max_data_slew_ps"]], [10, 20], 624)
            self.assertEqual(budget["setup"], ref["setup_rising"] + 44)
            self.assertEqual(budget["hold"], ref["hold_rising"] + 38)
            self.assertEqual(budget["high"], ref["min_high"] + 26)
            self.assertEqual(budget["low"], ref["min_low"] + 26)

    def test_missing_arc_and_wrong_corner(self):
        for corner in bench.CORNERS:
            tables = limits.tables(corner)
            for cell in limits.CELLS:
                for arc, edges in tables[cell].items():
                    for edge in edges:
                        bad = deepcopy(tables)
                        del bad[cell][arc][edge]
                        with self.assertRaisesRegex(ValueError, "incomplete"):
                            limits.validate(bad, corner)
        with self.assertRaisesRegex(ValueError, "corner"):
            limits.validate(limits.tables("tt"), "ss")
        for data, clock in (([10, 50], [9.999, 15]), ([10, 501], [10, 15])):
            with self.assertRaisesRegex(ValueError, "outside"):
                limits.capture("ff", data, clock, 435)

    @unittest.skipUnless("SKY130HD" in os.environ, "set SKY130HD to repeat Liberty extraction")
    def test_live_liberty(self):
        for corner in bench.CORNERS:
            self.assertEqual(limits.extract(Path(os.environ["SKY130HD"]), corner),
                             limits.tables(corner))


class ConnectedTile(unittest.TestCase):
    def check_burst(self, stem, corner, period, high, phase, cycles, rise=200, *, stress=False):
        row = registered.read(bench.HERE / (stem + ".json"))
        ff = registered.read(bench.HERE / "ff595-partial.json")
        self.assertEqual(row["hardware"], ff["hardware"])
        self.assertEqual(row["spef_sha256"], run.REFERENCE["sha256"]["routed.spef"])
        self.assertEqual(row["includes_sha256"], run.MODEL_HASHES[corner])
        self.assertEqual(row["liberty_sha256"], limits.SOURCES[corner]["sha256"])
        self.assertEqual(row["selected"], 1984)
        self.assertEqual(row["footprint"]["spare_bits"], ff["footprint"]["spare_bits"])
        self.assertEqual(row["footprint"]["spare_area_um2"], 40.0384)
        vdd, temp, _, step = bench.CORNERS[corner]
        self.assertEqual((row["corner"], row["supply_v"], row["temperature_c"], row["step_ps"]),
                         (corner, vdd, temp, step))
        self.assertEqual((row["period_ps"], row["high_ps"], row["phase_ps"], row["cycles"]),
                         (period, high, phase, cycles))
        self.assertEqual(row.get("stress", False), stress)
        words = registered.operands("tile", stress)
        stop = rise + (len(words) + 2) * period + max(2600, 4 * period + 100)
        self.assertEqual(row["source"], dict(rise_ps=rise, period_ps=period, stop_ps=stop,
                                             words=words + [words[-1]] * 3))
        self.assertEqual(row["startup"]["clear_pins"], 40)
        self.assertLess(row["startup"]["release_10_ps"][1], row["startup"]["first_rx_50_ps"])
        self.assertEqual(row["complete_overlap"], tile.complete_overlap(row))
        self.assertEqual(row["launch"], limits.launch(corner, row["observed"], period))
        self.assertTrue(row["launch"]["passed"])
        self.assertTrue(row["screen"]["passed"])
        self.assertFalse(row["tx"]["failures"])
        self.assertEqual(row["tx"]["transmitters"], 128)
        payload = (bench.HERE / (stem + "-pins.json")).read_bytes()
        self.assertEqual(sha256(payload).hexdigest(), row["events_sha256"])
        events = json.loads(payload)
        rd = tile.receiver(dict(source=row["source"], high_ps=high, corner=corner,
                                cycles=cycles, pins={}, name="tile",
                                capture_q=[f"out{i}" for i in range(40)],
                                capture_clocks=[f"pin_xout{i}_clk" for i in range(40)]))
        output = tile.capture(rd, events)
        self.assertEqual(output, row["output"])
        self.assertIsNone(registered.capture_failure(output))
        self.assertEqual(row["port_reads"]["delay_ps"], output["read_ps"])
        self.assertEqual(row["port_reads"]["bad_bits"], 0)
        ports = row["port_reads"]["samples"]
        for j, (sample, result) in enumerate(zip(ports, output["capture"][cycles:cycles+len(words)],
                                                 strict=True)):
            self.assertEqual(result["launch"], j)
            self.assertEqual(sample["time_ps"], result["read_ps"])
            self.assertEqual(int(sample["high"], 16), result["word"])
            self.assertEqual(int(sample["unknown"], 16), 0)
            self.assertEqual(sample["bad_bits"], 0)
        with self.assertRaises(ValueError):
            tile.capture(dict(rd, cycles=5 - cycles), events)
        if not stress:
            self.assertEqual(tile.pulse_errors(row, vdd), {})
            self.assertEqual(row["errors"], {})
            self.assertTrue(row["passed"])
        return row

    def test_ss_capture(self):
        row = self.check_burst("ss3290", "ss", 3290, 1400, -1060, 2, rise=1200)
        output = row["output"]
        self.assertEqual(output["read_ps"], 10350)
        self.assertEqual(output["common_ps"], [9361, 11205])
        self.assertEqual(output["margin_ps"]["setup"], 334.971)
        self.assertEqual(output["margin_ps"]["hold"], 708.582)

    def test_ff_capture(self):
        row = self.check_burst("ff595", "ff", 595, 255, -130, 2)
        output = row["output"]
        self.assertEqual(output["read_ps"], 1885)
        self.assertEqual(output["common_ps"], [1675.5, 2043.5])
        self.assertEqual(output["margin_ps"]["setup"], 46.377)
        self.assertEqual(output["margin_ps"]["hold"], 197.342)
        self.assertEqual(output["measured_ps"]["clock_slew"], [10.108, 14.817])

    def test_tt_capture(self):
        row = self.check_burst("tt624", "tt", 624, 303, -135, 3)
        self.assertTrue(row["complete_overlap"])
        self.assertEqual(min(h["tx"]["lead_rx_ps"] for h in row["handoffs"]), 130.943)
        output = row["output"]
        self.assertEqual(output["read_ps"], 2656)
        self.assertEqual(output["common_ps"], [2623.5, 2891.5])
        self.assertEqual(output["margin_ps"]["setup"], 76.462)
        self.assertEqual(output["margin_ps"]["hold"], 8.241)
        original = registered.verify("registered-tile")
        self.assertEqual(row["source"], original["source"])
        self.assertEqual(round(row["energy_pj"] - original["energy_pj"], 6), 1.924873)

    def test_tt_stress_reset(self):
        row = self.check_burst("tt624-stress", "tt", 624, 303, -135, 3, stress=True)
        payload = (bench.HERE / "tt624-stress-guards.json").read_bytes()
        self.assertEqual(sha256(payload).hexdigest(), row["guards_sha256"])
        guards = json.loads(payload)
        self.assertEqual(tile.stress.verify(row, guards), row["recovery"])
        self.assertEqual(row["recovery"]["failed_gaps"], dict(data_overlap=18, sink_overlap=36))
        self.assertEqual(row["errors"], dict(data_overlap=4, sink_overlap=8,
                                             **tile.pulse_errors(row, 1.8)))
        self.assertFalse(row["passed"])
        self.assertTrue(row["complete_overlap"])
        self.assertEqual(row["output"]["common_ps"], [2613.5, 2891.5])
        self.assertEqual(row["output"]["margin_ps"]["hold"], 3.221)
        del guards["recovery"]["n379"]
        with self.assertRaisesRegex(ValueError, "failure count"):
            tile.stress.verify(row, guards)

    def test_partial_overlap(self):
        for stem, count in (("ff595", [90, 96]), ("ss3290", [56, 60])):
            row = registered.read(bench.HERE / (stem + ".json"))
            self.assertFalse(row["complete_overlap"])
            for handoff in row["handoffs"]:
                self.assertEqual(handoff["tx"]["before_first_rx"], 0)
                self.assertEqual(handoff["tx"]["before_last_rx"], 256)
            high = [h["old_arithmetic_high"] for h in row["half_supply"]["tx"]]
            self.assertEqual([min(high), max(high)], count)

    def test_ff_incomplete(self):
        row = registered.read(bench.HERE / "ff595-partial.json")
        retry = registered.read(bench.HERE / "ff595.json")
        self.assertEqual(row["deck_sha256"], retry["deck_sha256"])
        self.assertEqual(row["observed_reads"], retry["port_reads"]["samples"][:2])
        self.assertEqual(row["verdict"], "incomplete")
        self.assertEqual(row["exit_code"], 143)
        self.assertEqual(row["includes_sha256"], run.MODEL_HASHES["ff"])
        self.assertEqual(row["spef_sha256"], run.REFERENCE["sha256"]["routed.spef"])
        self.assertLess(row["last_ps"], row["requested_ps"])
        self.assertEqual(row["startup"]["clear_pins"], 40)
        self.assertLess(row["startup"]["release_10_ps"][1], row["startup"]["first_rx_50_ps"])
        expected = [200 + (3 + i) * 595 + tile.READ_OFFSET["ff"] for i in range(6)]
        self.assertEqual(row["requested_reads_ps"], expected)
        self.assertEqual([r["time_ps"] for r in row["observed_reads"]],
                         [t for t in expected if t < row["last_ps"]])
        self.assertEqual(len(row["observed_reads"]), 2)
        for item, word in zip(row["observed_reads"], registered.operands("tile")[:2], strict=True):
            self.assertEqual(int(item["high"], 16), tile.connected.run.graph.reference("tile", word))
            self.assertEqual(int(item["unknown"], 16), 0)
            self.assertEqual(item["bad_bits"], 0)


class Probes(unittest.TestCase):
    def test_replay(self):
        for row in PROBES:
            c, p = row["corner"], row["period_ps"]
            v, temp, _, step = bench.CORNERS[c]
            self.assertEqual((v, temp, step), (row["supply_v"], row["temperature_c"], row["step_ps"]))
            self.assertEqual(row["spef_sha256"], run.REFERENCE["sha256"]["routed.spef"])
            self.assertEqual(row["liberty_sha256"], limits.SOURCES[c]["sha256"])
            if row["mode"] == "launch":
                self.assertEqual(row["selected"], 432)
                verdict = limits.launch(c, row["observed"], p)
                self.assertEqual(verdict, row["launch"])
            else:
                self.assertEqual((row["mode"], row["selected"]), ("clock", 172))
                verdict = run.clock_screen(c, p, row["clocks"])
                self.assertEqual(verdict, row["screen"])
            self.assertEqual(verdict["passed"], row["passed"])

    def test_input_guards(self):
        ff, ss, repaired = [row for row in PROBES if row["mode"] == "launch"]
        self.assertTrue(ff["passed"])
        self.assertEqual(ss["launch"]["slack_ps"]["tx_pre"], -326.427)
        self.assertEqual(repaired["launch"]["slack_ps"]["tx_pre"], 219.926)
        self.assertTrue(repaired["passed"])

    def test_duplicate_spares(self):
        deck = "\n".join(f"Xout{i} pin_xout{i}_clk load" for i in range(40))
        loaded = bench.add_spares({"deck": deck + "\n.control\n"})
        self.assertEqual(loaded["deck"].count(" clkinv_2\n"), 8)
        with self.assertRaises(ValueError):
            bench.add_spares(loaded)

    def test_table_coverage_is_separate_from_width(self):
        ff, ss = [row for row in PROBES if row["mode"] == "clock"
                  and not row["footprint"]["spare_bits"]]
        self.assertFalse(ff["screen"]["width_failure"])
        self.assertFalse(ff["passed"])
        self.assertEqual(len(ff["screen"]["outside_table"]), 10)
        self.assertEqual(ss["screen"]["outside_table"], [])
        self.assertEqual(ss["screen"]["worst"]["low"]["slack_ps"], -197.133)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            run.clock_screen("ff", 435, ff["clocks"][:-1])
        bad = deepcopy(ss["clocks"])
        bad[0]["delay"][1] = ss["period_ps"]
        with self.assertRaisesRegex(ValueError, "wrong edge"):
            run.clock_screen("ss", ss["period_ps"], bad)

    def test_same_eight_spares(self):
        loaded = [row for row in PROBES if row["footprint"]["spare_bits"]]
        self.assertEqual({row["corner"] for row in loaded}, set(bench.CORNERS))
        for row in loaded:
            self.assertTrue(row["passed"])
            self.assertEqual(row["footprint"]["spare_bits"], [6, 9, 16, 19, 26, 29, 36, 39])
            self.assertEqual(row["footprint"]["spare_area_um2"], 40.0384)


if __name__ == "__main__":
    unittest.main()
