"""Test root connectivity, nominal loads and the archived pulse and readout decisions."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from surfing.root_drive import drive, verify


class Connection(unittest.TestCase):
    def test_driver_is_the_only_link_to_extracted_port(self):
        source = (
            "Vclk clk 0 0\nRrc0 clk rc1 10\nCrc0 clk 0 10f\nCrc1 pin_clk clk 3f\n"
            "Rrc1 rc1 pin_clk 1\n.control\n.endc\n.end\n"
        )
        d = drive.attach(dict(deck=source), 1, insertion=211)
        rows = d["deck"].splitlines()
        self.assertEqual(
            [row for row in rows if "clk" in row.split()],
            ["Vclk clk 0 0", "Csrc0 clk 0 1f", "Rsrc clk pr 20"],
        )
        self.assertIn("Crc1 pin_clk port_clk 3f", rows)
        self.assertIn("Rrc0 port_clk rc1 10", rows)
        self.assertIn("Xpre pr 0 0 rail rail mid clkinv_2", rows)
        self.assertIn("Xdriver0 final_in 0 0 rail rail drive bufinv_16", rows)
        self.assertIn("Rentry drive port_clk 40", rows)
        self.assertEqual(d["insertion_ps"], 211)
        with self.assertRaisesRegex(ValueError, "bypasses"):
            drive.attach(dict(deck="Xextra clk out buffer\n" + source), 1)
        with self.assertRaisesRegex(ValueError, "clock route"):
            drive.attach(d, 1)

    def test_all_40_output_bits_alternate(self):
        words = drive.carry_words()
        self.assertEqual(words[:2], [0, (1 << 64) - 1])
        outputs = [drive.reg.connected.run.graph.reference("tile", w) for w in words[2:]]
        self.assertEqual(len(outputs), 4)
        self.assertEqual([outputs[0] >> k & 1023 for k in range(0, 40, 10)], [511, 512, 512, 511])
        self.assertEqual([a ^ b for a, b in zip(outputs, outputs[1:])], [(1 << 40) - 1] * 3)

    def test_load_and_transition_limits(self):
        net = drive.hardware(1, 4, 81.5893)
        self.assertEqual(net["source_load_ff"], 7.174)
        self.assertEqual(net["cell_area_um2"], 35.0336)
        self.assertEqual(net["output_load_ff"], 85.5893)
        self.assertFalse(drive.meets_limits(drive.hardware(1, 4, 1600), {}, [50, 60]))
        self.assertFalse(drive.meets_limits(net, {}, [40, 1500]))


class Evidence(unittest.TestCase):
    def test_screens(self):
        verify.verify()
        weak = drive.reg.read(verify.HERE / "screens.json")[0]
        self.assertFalse(weak["passed"])
        self.assertLess(weak["driver"]["clocks"]["port"]["peak_v"][1], 1.62)
        self.assertIn(["port_clk", 0.9], weak["driver"]["clocks"]["port"]["bad_crossings"])

    def test_reject_different_route_or_measurements(self):
        payload = (verify.HERE / "dot-pins.json").read_bytes()
        for group, field in (
            ("hardware", "source_load_ff"),
            ("hardware", "output_load_ff"),
            ("clocks", "close"),
            ("clocks", "late"),
        ):
            row = drive.reg.read(verify.HERE / "dot.json")
            target = row["driver"][group]
            if group == "hardware":
                target[field] += 1
            else:
                key = "delay_ps" if field == "close" else "skew_ps"
                target[field][key][1] += 1
            with self.subTest(group=group, field=field), self.assertRaises(ValueError):
                verify.integrated(row, payload)

    def test_tile_requires_all_capture_bits(self):
        row = drive.reg.read(verify.HERE / "tile-boundary.json")
        row["driver"]["clocks"]["capture"]["pins"] -= 1
        with self.assertRaisesRegex(ValueError, "capture"):
            verify.tile(row)

    def test_first_capture_interval(self):
        original = drive.reg.read(verify.HERE / "tile-boundary.json")
        short = drive.reg.read(verify.HERE / "tile-short.json")
        self.assertEqual(original["driver"]["clocks"]["capture"]["interval_ps"][1], 649.851)
        self.assertEqual(short["driver"]["clocks"]["capture"]["interval_ps"][1], 646.0)
        short["pulse_slack_ps"]["high"] += 10
        with self.assertRaisesRegex(ValueError, "timing"):
            verify.tile(short, high=336)

    def test_per_pin_pulse_guard(self):
        row = drive.reg.read(verify.HERE / "tile-624-pins.json")
        row["pins"][12]["high"][0] = 170
        with self.assertRaisesRegex(ValueError, "width decision"):
            verify.boundary(row, "tile_reg", 532, "tt", 624, 360, 304, -135)

    def test_direct_tile_control_detects_hold_failure(self):
        control = verify.tile_control()
        self.assertEqual(control["output"]["margin_ps"]["hold"], -19.632)
        self.assertEqual(control["annotation"]["route"], "tile_reg")
        self.assertTrue(control["launch"]["passed"])

    def test_full_tile_uses_one_fixed_read(self):
        row = drive.reg.read(verify.HERE / "tile.json")
        payload = (verify.HERE / "tile-pins.json").read_bytes()
        self.assertTrue(row["passed"])
        self.assertEqual(row["output"]["read_ps"], 2960)
        self.assertEqual(row["output"]["common_ps"], [2923.5, 3197.5])
        self.assertEqual(row["output"]["margin_ps"]["hold"], 11.805)
        self.assertEqual(row["half_supply"]["ordered_driver_pulses"], 11016)
        row["output"]["capture"][5]["word"] ^= 1
        with self.assertRaises(ValueError):
            verify.integrated(row, payload, full_tile=True)

    def test_fixed_reference(self):
        row = drive.reg.read(verify.HERE / "dot.json")
        row["insertion_ps"] = 0
        with self.assertRaises(ValueError):
            verify.integrated(row, (verify.HERE / "dot-pins.json").read_bytes())


if __name__ == "__main__":
    unittest.main()
