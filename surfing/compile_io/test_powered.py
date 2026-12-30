"""Replay fixed generator and port budgets and challenge launch edge pairing."""

from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import unittest

from surfing.compile_io import check, powered
from surfing.readout import registered as reg
from surfing.registered_pvt import limits

HERE = Path(__file__).resolve().parent / "evidence"
POWER = HERE / "powered"


def read(name):
    return reg.read(POWER / (name + ".json"))


def guard(row):
    return powered.timing_guard(
        row["source"], row["driver"], row["direct_high_ps"], row["insertion_ps"], row["step_ps"]
    )


class Source(unittest.TestCase):
    def test_drive_and_wire_budget(self):
        for name, cap, delay, high in (("rv32", 155.603, 232, 416), ("hamming", 46.1849, 195, 342)):
            screen = read(name + "-probe")
            row = read(name)
            self.assertTrue(screen["passed"] and row["passed"])
            self.assertEqual(row["controls"], screen["controls"])
            self.assertEqual(row["direct_deck_sha256"], screen["direct_deck_sha256"])
            self.assertEqual(row["graph_sha256"], screen["graph_sha256"])
            self.assertEqual(row["annotation"], screen["annotation"])
            route = reg.read(HERE / "routes" / (row["annotation"]["route"] + ".json"))
            self.assertEqual(row["annotation"], dict(route["annotation"], output_load_ff=6))
            self.assertEqual(screen["proposed"], powered.budget(screen["driver"], row["direct_high_ps"]))
            self.assertEqual(screen["proposed"], dict(insertion_ps=delay, source_high_ps=high))
            self.assertEqual((row["insertion_ps"], row["source_high_ps"]), (delay, high))
            self.assertEqual(row["port_guard"], guard(row))
            self.assertTrue(guard(row)["passed"])
            for measured in (screen, row):
                driver = measured["driver"]
                hw = driver["hardware"]
                self.assertEqual(
                    hw, powered.drive.hardware(1, 4, measured["controls"]["clk"]["known_ff"])
                )
                self.assertEqual(hw["output_load_ff"], cap)
                self.assertEqual(
                    measured["energy_per_clock_pj"],
                    round(driver["energy_pj"] / len(measured["source"]["words"]), 6),
                )
                self.assertTrue(
                    powered.drive.meets_limits(hw, driver["clocks"], driver["intermediate_slew_ps"])
                )
                pins = measured["annotation"]["clock"]["pin_names"]
                self.assertEqual(set(driver["edges"]), {"clk", "port_clk", *pins})
                times = [driver["edges"][p]["rise_ps"] for p in pins]
                self.assertEqual(
                    driver["clocks"]["buffers"]["skew_ps"],
                    reg.span([max(t) - min(t) for t in zip(*times, strict=True)]),
                )

    def test_shifted_missing_or_extra_edges(self):
        source = read("hamming")
        for pin in ("clk", "port_clk", source["annotation"]["clock"]["pin_names"][0]):
            for action in ("missing", "extra"):
                r = deepcopy(source)
                edges = r["driver"]["edges"][pin]
                if action == "missing":
                    edges["fall_ps"].pop()
                else:
                    extra = edges["fall_ps"][0] + 60
                    edges["rise_ps"].insert(1, extra)
                    edges["fall_ps"].insert(1, extra + 5)
                self.assertFalse(guard(r)["passed"], (pin, action))
        for field in ("rise_ps", "fall_ps"):
            r = deepcopy(source)
            r["driver"]["edges"]["port_clk"][field][1] += 15
            self.assertIn(field, guard(r)["errors"])
        self.assertFalse(guard(dict(source, insertion_ps=245))["passed"])
        self.assertFalse(guard(dict(source, direct_high_ps=342))["passed"])

    def test_identical_waveform_and_registered_reads(self):
        r = read("hamming")
        old = read("generator-pairing")
        direct = reg.read(HERE / "routed-small_hd-balanced/holdout/results.json")
        self.assertEqual(direct["deck_sha256"], r["direct_deck_sha256"])
        self.assertEqual(old["errors"], {"launch": 24})
        self.assertFalse(old["passed"])
        self.assertEqual(old["launch"], r["driver"]["generator_pairing"])
        a = r["registered"]
        for key in ("samples_sha256", "deck_sha256"):
            self.assertEqual(old[key], a[key])
        self.assertEqual(a["source"]["words"], direct["source"]["words"])
        self.assertEqual(a["annotation"], direct["annotation"])
        self.assertEqual(a["expected"], direct["expected"])
        self.assertEqual(a["read_ps"], direct["read_ps"] + r["insertion_ps"])
        self.assertEqual(a["data_offset_ps"], direct["data_offset_ps"] + r["insertion_ps"])
        self.assertEqual(a["core"]["launch"]["changes"], 129)
        self.assertEqual(a["core"]["launch"]["failures"], {})
        self.assertTrue(a["passed"])
        self.assertEqual(a["launch"], limits.launch("tt", a["input"], 650))
        self.assertEqual(a["drivers"]["groups"]["root"]["drivers"], r["driver"]["clocks"]["port"])
        n = a["coverage"]["receivers"]
        d = check.receiver(
            dict(
                a,
                graph=dict(outputs=list(range(n))),
                pins={},
                insertion_ps=r["insertion_ps"],
                capture_clocks=[f"pin_xout{i}_clk" for i in range(n)],
                capture_q=[f"out{i}" for i in range(n)],
            )
        )
        self.assertEqual(
            a["events_sha256"], sha256((POWER / "hamming-pins.json").read_bytes()).hexdigest()
        )
        self.assertEqual(a["output"], check.capture(d, read("hamming-pins")))
        for key in ("tx_pre", "tx_post", "ext_pre", "ext_post"):
            low = deepcopy(a["input"])
            low[key][0] = a["launch"]["budget_ps"][key] - 0.001
            self.assertFalse(limits.launch("tt", low, 650)["passed"])

    def test_only_one_crossing_between_launches(self):
        roots = [200, 850, 1500, 2150]
        d = dict(
            source=dict(period_ps=650, words=[0, 1, 0, 1]),
            data_offset_ps=10,
            insertion_ps=195,
            supply_v=1.8,
            groups=[[0]],
            annotation=dict(ideal=False),
            roots=["f0"],
            pins=dict(leaves=[["f0"]]),
        )
        time = list(range(0, 3200, 5))
        clock = [1.8 * any(r + 550 <= t < r + 870 for r in roots) for t in time]

        def run(first=1210, extra=False, design=d):
            data = [1.8 * ((extra and 1150 <= t < 1165) or first <= t < 1860 or t >= 2510) for t in time]
            return check.input_check(design, time, dict(f0=clock, pin_xtx0_d=data), roots)

        self.assertFalse(run()["failures"])
        self.assertEqual(run()["launch_10pct_delay_ps"], [545.5, 545.5])
        self.assertTrue(run(design=dict(d, insertion_ps=0))["failures"])
        self.assertTrue(run(first=1040)["failures"])
        self.assertTrue(run(extra=True)["failures"])


if __name__ == "__main__":
    unittest.main()
