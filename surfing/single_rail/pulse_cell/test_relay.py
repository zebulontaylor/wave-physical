"""Check physical geometry, model binding and sampled pulse measurements offline."""

from hashlib import sha256
import json
import unittest

from surfing.single_rail.pulse_cell import layout, probe
from surfing.layout.compare import flatten, match, read

HERE = layout.HERE
REPORT = json.loads((HERE / "pulse_relay.json").read_text())


class RelayTest(unittest.TestCase):
    def test_layout(self):
        cell = layout.make()
        self.assertEqual(layout.abstract(cell), (HERE / "pulse_relay.lef").read_text())
        self.assertEqual(layout.fold.digest(HERE / "pulse_relay.lef"),
                         REPORT["sha256"]["pulse_relay.lef"])
        self.assertEqual(layout.fold.digest(HERE / "source.spice"),
                         REPORT["sha256"]["source.spice"])
        self.assertEqual((cell.width, layout.H), (11*460, 2720))
        self.assertEqual(REPORT["area_um2"], cell.width*layout.H/1e6)
        self.assertEqual(sha256(cell.script().encode()).hexdigest(),
                         REPORT["tcl_sha256"])
        self.assertEqual(REPORT["abutment"]["items"], 0)
        self.assertEqual(REPORT["drc_errors"], 0)
        self.assertEqual(REPORT["access_drc_errors"], 0)
        self.assertTrue(REPORT["mos_graph_match"] and REPORT["gds_roundtrip_match"])

    def test_devices(self):
        source = read((HERE / "source.spice").read_text())
        model = HERE / "pulse_relay.spice"
        self.assertEqual(layout.fold.digest(model), REPORT["sha256"][model.name])
        ports, params, body = read(model.read_text())[layout.NAME]
        self.assertEqual(ports, ["d", "e", "fast", "x", "vdd"])
        fets = [row for row in body if row[0][0].startswith("x")]
        extracted = list(flatten({layout.NAME: (ports, params, fets)}, layout.NAME))
        self.assertEqual(len(extracted), 6)
        match(list(flatten(source, layout.NAME)), extracted, {pin: pin for pin in ["0", *ports]})

    def test_pulses(self):
        report = json.loads((HERE / "probe.json").read_text())
        self.assertEqual(report["cell_sha256"], REPORT["sha256"]["pulse_relay.spice"])
        self.assertEqual(report["words"], list(probe.WORDS))
        self.assertEqual(report["period_ps"], probe.PERIOD)
        self.assertEqual(report["eval_width_ps"], probe.E)
        self.assertEqual(report["fast_width_ps"], probe.FAST)
        self.assertEqual(report["fast_lead_ps"], probe.ADVANCE)
        self.assertEqual(set(report["loads_ff"]), set(map(str, probe.LOADS)))
        for case in report["loads_ff"].values():
            for bit, slot in zip(probe.WORDS, case["slots"], strict=True):
                if bit:
                    self.assertGreaterEqual(slot["peak_v"], .9*probe.VDD)
                    self.assertLess(slot["ready_ps"], probe.FAST-probe.ADVANCE)
                    self.assertLess(slot["low_ps"], probe.PERIOD-probe.FAST-15)
                else:
                    self.assertLess(slot["peak_v"], .1*probe.VDD)


if __name__ == "__main__":
    unittest.main()
