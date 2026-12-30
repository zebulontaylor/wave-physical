"""Exercise the full relay and port inventory with sampled tile bursts."""

from array import array
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from surfing.single_rail import tile_check, tile_vectors
from surfing.tile.trace import payload_sha256


def fixture(words=(0, 0x0004000300020001, 0xffffffffffffffff, 0xffffffffffffffff, 0)):
    period = 600
    launches = [period * (i + 1) for i in range(len(words))]
    stop = launches[-1] + 1500
    time = list(range(0, stop + 1, 5))
    meta = dict(period_ps=period, launches_ps=launches, guard_ps=30, supply_v=1,
                stop_ps=stop, area_um2=100, step_ps=5, stages=[], words=list(words), outputs={})
    volts = {"i(vdd)": [-.001] * len(time)}
    sums = [tile_vectors.sums(word) for word in words]
    for bank, count in enumerate((16, 10)):
        offset = bank * period
        stage = dict(root=f"phase{bank}", eval_root=f"eval{bank}", open_ps=offset,
                     close_ps=offset + 300, eval_open_ps=offset + 100, eval_close_ps=offset + 200,
                     min_leaf_ps=280, min_eval_ps=90, x_late_ps=70, reset_late_ps=60, pulses=[])
        meta["stages"].append(stage)
        for pin, start, width in ((stage["root"], 0, 300), (stage["eval_root"], 100, 100)):
            volts[pin] = [0] * len(time)
            for launch in launches:
                first = (launch + offset + start) // 5
                last = first + width // 5
                volts[pin][first:last] = [1] * (last - first)
                volts[pin][first] = volts[pin][last] = .5
        for product in range(4):
            for bit in range(count):
                name = f"d{product}_l{bank}_{34 + bit}"
                pins = {pin: f"pin_{name}_{pin}" for pin in ("d", "e", "fast", "x")}
                values = [(row[product] >> (bit % 10)) & 1 for row in sums]
                pulse = dict(name=name, values=values, **pins)
                stage["pulses"].append(pulse)
                for pin in pins.values():
                    volts[pin] = [0] * len(time)
                for launch, value in zip(launches, values, strict=True):
                    for pin, start, end, level in (("fast", 25, 325, 1), ("e", 140, 240, 1),
                                                   ("d", 0, period, value), ("x", 175, 350, value)):
                        first = (launch + offset + start) // 5
                        last = (launch + offset + end) // 5
                        volts[pins[pin]][first:last] = [level] * (last - first)
                if bank == 1:
                    output = f"sums{10 * product + bit}"
                    pulse["output"] = output
                    meta["outputs"][output] = values
                    volts[output] = volts[pins["x"]].copy()
    return meta, time, volts


class TileCheckTest(unittest.TestCase):
    def test_read_and_power(self):
        meta, time, volts = fixture()
        # Only complete periods after the first read contribute to occupied power.
        volts["i(vdd)"][:1800//5] = [-.004] * (1800//5)
        result = tile_check.audit(meta, time, volts)
        self.assertEqual(result["verdict"], "pass", result["diagnostics"])
        self.assertEqual(result["observed_words"], [[0] * 4, [3, 4, 6, 8], [900] * 4,
                                                    [900] * 4, [0] * 4])
        self.assertEqual(result["expected_words"], result["observed_words"])
        self.assertEqual([stage["pulses"] for stage in result["stages"]], [64, 40])
        self.assertEqual(result["occupied_start"], 2)
        self.assertAlmostEqual(result["occupied_pj"], .6)
        self.assertAlmostEqual(result["occupied_mw"], 1)
        fixed = tile_check.audit(*fixture(meta["words"][::-1]), read_ps=result["read_ps"])
        self.assertEqual(fixed["verdict"], "pass", fixed["diagnostics"])
        self.assertTrue(fixed["fixed_read"])
        self.assertGreaterEqual(fixed["min_margin_ps"], 20)

    def test_one_read_for_all_four_products(self):
        meta, time, volts = fixture()
        # An otherwise valid read falls too close to the last product's FAST fall.
        pin = "pin_d3_l1_43_fast"
        for launch in meta["launches_ps"]:
            last = (launch + 600 + 325) // 5
            volts[pin][last - 3:last] = [0] * 3
        result = tile_check.audit(meta, time, volts, read_ps=895)
        self.assertEqual(result["observed_words"], result["expected_words"])
        self.assertIn("read", result["errors"])
        self.assertLess(result["min_margin_ps"], 20)

    def test_last_relay_faults(self):
        for pin, stamp, level, error in (("pin_d3_l0_49_d", 1905, 1, "d"),
                                         ("pin_d3_l1_43_d", 2670, 0, "d"),
                                         ("pin_d3_l1_43_e", 2580, 0, "e"),
                                         ("pin_d3_l1_43_fast", 2475, 0, "fast"),
                                         ("pin_d3_l1_43_x", 2660, .8, "x"),
                                         ("pin_d3_l1_43_x", 2890, .2, "reset")):
            with self.subTest(pin=pin, stamp=stamp):
                meta, time, volts = fixture()
                volts[pin][stamp//5] = level
                result = tile_check.audit(meta, time, volts, read_ps=860)
                self.assertEqual(result["observed_words"], result["expected_words"])
                self.assertIn(error, result["errors"], result["diagnostics"])

    def test_all_remote_bits(self):
        meta, time, volts = fixture()
        # A missing bit at the remote port leaves the local X untouched.
        stamp = 1800 + 860
        for bit in range(40):
            pin = f"sums{bit}"
            volts[pin][stamp//5] = .5
            actual = tile_check._read(time, volts, stamp, 1)
            expected = [900] * 4
            expected[bit//10] = None
            self.assertEqual(actual, expected)
            volts[pin][stamp//5] = volts[pin][stamp//5 - 1]
        volts["sums39"][stamp//5] = .5
        result = tile_check.audit(meta, time, volts, read_ps=860)
        self.assertIn("output", result["errors"])
        self.assertEqual(result["observed_words"][2], [900, 900, 900, None])

    def test_arithmetic_independent_of_relay_expectations(self):
        meta, time, volts = fixture()
        meta["words"][1] = 0
        result = tile_check.audit(meta, time, volts)
        self.assertEqual(result["errors"], {"output": 1})
        self.assertEqual(result["observed_words"][1], [3, 4, 6, 8])

    def test_fail_closed(self):
        for key, value in (("guard_ps", 29), ("step_ps", 6), ("words", [0] * 4)):
            meta, time, volts = fixture()
            meta[key] = value
            with self.assertRaises(ValueError):
                tile_check.audit(meta, time, volts)
        meta, time, volts = fixture()
        meta["stages"][0]["pulses"].pop()
        with self.assertRaisesRegex(ValueError, "relay count"):
            tile_check.audit(meta, time, volts)
        meta, time, volts = fixture()
        meta["stages"][0]["pulses"][0]["d"] = "pin_d0_l0_35_d"
        with self.assertRaisesRegex(ValueError, "aliased"):
            tile_check.audit(meta, time, volts)
        meta, time, volts = fixture()
        meta["stages"][1]["pulses"][-1]["output"] = "sums38"
        with self.assertRaisesRegex(ValueError, "output"):
            tile_check.audit(meta, time, volts)
        meta, time, volts = fixture()
        meta["stages"][1]["min_eval_ps"] = float("nan")
        with self.assertRaisesRegex(ValueError, "bounds"):
            tile_check.audit(meta, time, volts)
        meta, time, volts = fixture()
        del volts["sums39"]
        with self.assertRaisesRegex(ValueError, "incomplete"):
            tile_check.audit(meta, time, volts)

    def test_raw_payload(self):
        meta, time, volts = fixture()
        with TemporaryDirectory() as folder:
            path = Path(folder) / "trace.raw"
            with path.open("wb") as file:
                header = (f"Plotname: Transient Analysis\nFlags: real\nNo. Variables: {len(volts)+1}\n"
                          f"No. Points: {len(time)}\nVariables:\n0 time time\n")
                for i, pin in enumerate(volts, 1):
                    name = pin if pin == "i(vdd)" else f"v({pin})"
                    kind = "current" if pin == "i(vdd)" else "voltage"
                    header += f"{i} {name} {kind}\n"
                file.write((header + "Binary:\n").encode())
                for t, row in zip(time, zip(*volts.values(), strict=True), strict=True):
                    array("d", [t * 1e-12, *row]).tofile(file)
            result = tile_check.measure(meta, path)
            self.assertEqual(result["verdict"], "pass", result["diagnostics"])
            self.assertEqual(result["samples_sha256"], payload_sha256(path))
