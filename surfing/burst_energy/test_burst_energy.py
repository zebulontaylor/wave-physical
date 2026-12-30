"""Replay the nominal measurements and perturb the pulse and energy records."""

import gzip
import json
import unittest

from surfing.burst_clock.generator import burst
from surfing.burst_energy import adapter, audit, connected, plot, timing


class BurstEnergyTests(unittest.TestCase):
    def test_preserve_commands(self):
        source = "\n".join([*burst(), adapter.DRIVER, "Xother keep 0"])
        d = {
            "slots": [(0, 0x1234), None, (0, 0)],
            "deck": source,
            "source": {"stop_ps": 22222, "words": [0x12340000] + [0] * 9},
        }
        out = connected.gated(d)
        self.assertEqual(out["source"], {"stop_ps": 22222, "words": [0x12340000, 0, 0, 0]})
        self.assertEqual(out["slots"], d["slots"])
        self.assertEqual(d["deck"], source)
        self.assertNotIn("Vgate ", out["deck"])
        with self.assertRaises(ValueError):
            connected.gated(out)

    def test_changes_one_original_cell(self):
        source = "\n".join([*burst(), adapter.DRIVER, "Xother keep 0"])
        body = adapter.patch(source, adapter.Gate())
        self.assertTrue(body.startswith("\n".join(burst())))
        self.assertEqual(body.splitlines()[-1], "Xother keep 0")
        self.assertNotIn(adapter.DRIVER, body)
        self.assertEqual(body.count("Xsp0n "), 1)
        with self.assertRaises(ValueError):
            adapter.patch(body, adapter.Gate())
        with self.assertRaises(ValueError):
            adapter.patch(source + "\n" + adapter.DRIVER, adapter.Gate())
        with self.assertRaises(ValueError):
            adapter.patch(adapter.DRIVER, adapter.Gate())
        short = "\n".join([*burst(count=2), adapter.DRIVER])
        with self.assertRaisesRegex(ValueError, "five clocks"):
            adapter.patch(short, adapter.Gate())

    def test_pilot_replay(self):
        row = audit.verify()
        gated = row["cases"]["gated"]
        self.assertEqual(gated["pins"], 24)
        self.assertGreaterEqual(min(gated["permit_margin_ps"].values()), 26)
        self.assertEqual(row["hardware"]["net_area_um2"], 65.0624)
        self.assertGreater(row["fixture_change_pj"], 0)

    def test_clock_network(self):
        report = timing.verify()
        self.assertGreater(report["saved_pj"], 0)
        groups = report["cases"]["gated"]["groups"]
        self.assertEqual(groups["transmit"]["pins"] + groups["assist"]["pins"], 274)
        for group in ("transmit", "assist", "taps", "spine"):
            self.assertEqual(groups[group]["pulses_each"], 2)
        for group in ("early", "late", "launch_latches"):
            self.assertEqual(groups[group]["pulses_each"], 5)

    def test_connected(self):
        report = connected.verify()
        self.assertTrue(report["passed"])
        self.assertEqual(report["guard_below_step"], ["gated"])
        self.assertEqual(report["min_guard_ps"]["gated"], 0.12)
        self.assertGreater(report["saved_pj_per_command"], 0)
        self.assertGreaterEqual(min(report["permit_margin_ps"].values()), 26)
        for name, fronts in (("original", 10), ("gated", 4)):
            row = report["cases"][name]
            self.assertEqual(row["arithmetic"]["ordered_driver_pulses"], fronts * 306)
            self.assertEqual([r["observed"] for r in row["reads"]], [[186, 130], [900, 900]])
            self.assertEqual(len(row["bursts"]["source"]["rise_ps"]), 10)

    def test_reject_mixed_trim(self):
        rows = connected.verify()["cases"]
        rows["gated"]["select_ff"] -= 5
        with self.assertRaisesRegex(ValueError, "select_ff"):
            connected.compare(adapter.HERE / "cpu", rows)

    def test_trimmed_connected(self):
        folder = adapter.HERE / "cpu_trim"
        row = connected.verify(folder)
        self.assertTrue(row["passed"])
        self.assertFalse(row["guard_below_step"])
        self.assertEqual(row["cases"]["gated"]["select_ff"], 9.41)
        self.assertGreater(row["saved_pj_per_command"], 0)
        self.assertEqual(plot.render(folder), (folder / "energy.svg").read_text())

    def test_trimmed_restart(self):
        row = audit.verify(adapter.HERE / "pilot_trim")
        self.assertEqual(row["schedule"]["trim"]["select"], 9.41)
        self.assertGreaterEqual(min(row["cases"]["gated"]["permit_margin_ps"].values()), 26)

    def test_reject_reassigned_energy(self):
        rows = connected.verify()["cases"]
        slots = rows["gated"]["energy"]["root_intervals_pj"]
        slots[0], slots[1] = slots[1], slots[0]
        with self.assertRaisesRegex(ValueError, "different VDD integral"):
            connected.compare(adapter.HERE / "cpu", rows)

    def test_reject_extra_runt(self):
        pins = self.pilot()
        pins["sp0"]["10"][0].append(36000)
        with self.assertRaisesRegex(ValueError, "extra or missing pulse"):
            audit.clock_report(pins, True)

    def test_reject_wrong_clocks(self):
        pins = self.pilot()
        for marks in pins["sp0"].values():
            for times in marks:
                times[1] += 640
        with self.assertRaisesRegex(ValueError, "unexpected launch index"):
            audit.clock_report(pins, True)

    def test_reject_early_disable(self):
        pins = self.pilot()
        for marks in pins["permit"].values():
            marks[0][0] -= 130
        with self.assertRaisesRegex(ValueError, "within 26 ps"):
            audit.clock_report(pins, True)

    def test_reject_truncated_current(self):
        data = gzip.decompress((audit.HERE / "timing/gated.iv.gz").read_bytes())
        with self.assertRaisesRegex(ValueError, "cover the transient"):
            audit.charge(data[:-24], True, timing.STOP, timing.TRIAL.step)

    def test_reject_missing_capture(self):
        sample = json.loads(gzip.decompress((audit.HERE / "timing/gated.pins.json.gz").read_bytes()))
        sample["edges"]["pin_xout2_clk"]["90"][0].pop()
        with self.assertRaisesRegex(ValueError, "extra or missing pulse"):
            timing.inspect(sample, True)

    @staticmethod
    def pilot():
        return json.loads((audit.HERE / "pilot/gated.pins.json").read_bytes())
