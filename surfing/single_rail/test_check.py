"""Exercise the electrical audit with sampled latch windows and injected faults."""

from array import array
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from surfing.single_rail.check import audit, measure


def fixture(bits=(0, 0, 1, 1, 0)):
    launches = [200 * (i + 1) for i in range(len(bits))]
    time = list(range(0, launches[-1] + 301, 5))
    stage = dict(root="clk", open_ps=0, close_ps=100, min_leaf_ps=90, q_late_ps=60, latches=[
        dict(d="d", gate="g", q="q", values=bits),
        dict(d="d2", gate="g2", q="q2", values=bits)])
    meta = dict(period_ps=200, launches_ps=launches, guard_ps=20, supply_v=1,
                stop_ps=time[-1], area_um2=10, step_ps=5, stages=[stage])
    volts = {"i(vdd)": [-.001] * len(time)}
    for pin, delay in (("clk", 0), ("g", 10), ("g2", 20)):
        volts[pin] = [int(any(t0 + delay <= t < t0 + delay + 100 for t0 in launches))
                      for t in time]
    for start in launches:
        volts["clk"][start//5] = volts["clk"][(start+100)//5] = .5
    for pin, delay in (("d", -40), ("q", 40), ("d2", -40), ("q2", 50)):
        volts[pin] = [bits[max(0, min(len(bits)-1, (t - delay) // 200 - 1))] for t in time]
    return meta, time, volts


class TestWindows(unittest.TestCase):
    def test_training_and_transfer(self):
        meta, time, volts = fixture()
        result = audit(meta, time, volts)
        self.assertEqual(result["verdict"], "pass")
        self.assertAlmostEqual(result["energy_pj"], 1.3)
        self.assertAlmostEqual(result["occupied_mw"], 1)
        self.assertEqual(result["occupied_start"], 1)
        self.assertGreaterEqual(result["min_margin_ps"], 20)
        fresh = fixture((1, 1, 0, 0, 1))
        fixed = audit(*fresh, read_ps=result["read_ps"])
        self.assertEqual(fixed["verdict"], "pass")
        self.assertTrue(fixed["fixed_read"])
        for delay in (60, 190):
            self.assertIn("read", audit(*fresh, read_ps=delay)["errors"])

    def test_clock_faults(self):
        for pin, start, end, value in (("clk", 400, 500, 0), ("g", 350, 360, 1),
                                        ("g2", 650, 660, .8), ("g", 290, 310, 0)):
            meta, time, volts = fixture()
            volts[pin][start//5:end//5] = [value] * ((end-start)//5)
            self.assertIn("gate", audit(meta, time, volts)["errors"])

    def test_delayed_leaf(self):
        meta, time, volts = fixture()
        stage = meta["stages"][0]
        stage.update(q_late_ps=140)
        for pin in ("g", "g2", "q", "q2", "d", "d2"):
            volts[pin] = [volts[pin][0]] * 14 + volts[pin][:-14]
        self.assertEqual(audit(meta, time, volts)["verdict"], "pass")

    def test_rail_faults(self):
        for pin, stamp, value in (("d", 590, 0), ("d", 735, .89), ("q", 460, .12),
                                  ("q2", 840, .88), ("q", 750, 0)):
            meta, time, volts = fixture()
            volts[pin][stamp//5] = value
            self.assertIn(pin[0], audit(meta, time, volts)["errors"])

    def test_glitch_during_change(self):
        meta, time, volts = fixture()
        volts["q"][650//5] = 0
        self.assertIn("capture", audit(meta, time, volts)["errors"])

    def test_physical_outputs(self):
        meta, time, volts = fixture()
        meta["words"] = [0, 0, 0x10001, 0x10001, 0]
        stage = meta["stages"][0]
        stage["latches"] = []
        for i in range(10):
            output = f"sum{i}"
            q = f"q{i}"
            bits = [int(bool(word) and i == 0) for word in meta["words"]]
            volts[q] = volts["q"] if i == 0 else [0] * len(time)
            volts[output] = volts[q].copy()
            stage["latches"].append(dict(d="d" if i == 0 else q, gate="g",
                                         q=q, values=bits, output=output))
        result = audit(meta, time, volts)
        self.assertEqual(result["verdict"], "pass")
        self.assertEqual(result["observed_words"], [0, 0, 1, 1, 0])
        volts["sum0"][time.index(600 + int(result["read_ps"]) // 5 * 5)] = .4
        fixed = audit(meta, time, volts, result["read_ps"])
        self.assertIn("output", fixed["errors"])
        self.assertIn("read", fixed["errors"])

    def test_prefill_and_late_capture(self):
        meta, time, volts = fixture()
        volts["q"][:200//5] = [.5] * (200//5)
        self.assertEqual(audit(meta, time, volts)["verdict"], "pass")
        volts["q"][640//5:700//5] = [0] * 12
        self.assertIn("q", audit(meta, time, volts)["errors"])

    def test_binary_raw(self):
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
            self.assertEqual(measure(meta, path)["verdict"], "pass")
            with path.open("ab") as file:
                file.write(b"x")
            with self.assertRaises(ValueError):
                measure(meta, path)
