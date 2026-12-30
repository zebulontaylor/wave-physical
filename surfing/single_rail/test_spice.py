"""Check coupled terminal binding and phase timing without running ngspice."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from surfing.reference import hd
from surfing.single_rail import map as mapping, spice

DESIGN = dict(inputs=["a0"], outputs=["sum0"], phases=["phase0"], cells=[
    dict(name="l0", type="dlxtp_1", stage=0, pins=dict(D="a0", GATE="phase0", Q="sum0"))
])
NETS = {
    "a0": {"a0": "output", "l0:D": "input"},
    "phase0": {"phase0": "output", "l0:GATE": "input"},
    "sum0": {"l0:Q": "output", "sum0": "input"},
}
SPEF = """*DESIGN_FLOW "PIN_CAP NONE"
*DELIMITER :
*C_UNIT 1 PF
*R_UNIT 1 OHM
*NAME_MAP
*1 a0
*2 phase0
*3 sum0
*4 l0
*D_NET *1 0.003
*CONN
*P a0 I
*I *4:D I
*CAP
1 a0 0.002
2 *4:D *4:GATE 0.001
*RES
1 a0 *4:D 5
*END
*D_NET *2 0.003
*CONN
*P phase0 I
*I *4:GATE I
*CAP
1 phase0 0.002
2 *4:GATE *4:D 0.001
*RES
1 phase0 *4:GATE 8
*END
*D_NET *3 0.002
*CONN
*I *4:Q O
*P sum0 O
*CAP
1 sum0 0.002
*RES
1 *4:Q sum0 9
*END
"""


class SpiceTest(unittest.TestCase):
    def test_long_burst_keeps_edge_centers(self):
        text = spice.source("phase0", 0, [(1000005, 1)], 40, 1.8)
        self.assertIn("999985p 0.0 1000025p 1.8", text)

    def test_relay_and_independent_phase_sources(self):
        design = dict(DESIGN, evaluates=["eval0"], cells=[
            dict(name="r0", type="pulse_relay", stage=0,
                 pins=dict(D="a0", E="eval0", FAST="phase0", X="sum0"))])
        names = dict(a0="a0", eval0="eval0", phase0="phase0", sum0="sum0")
        names.update({f"r0:{pin}": f"pin_r0_{pin.lower()}" for pin in ("D", "E", "FAST", "X")})
        schedule = dict(period_ps=1000, phases_ps=[1200], widths_ps=[600],
                        eval_ps=[1350], eval_width_ps=200, guard_ps=30,
                        stages=[dict(min_leaf_ps=500, min_eval_ps=160, x_late_ps=200,
                                     reset_late_ps=100)])
        ports = {"pulse_relay": "D E FAST X vdd".split()}
        text, meta = spice.deck(design, schedule, [1], ports, names, [], [{"r0": 1}], "tt", 10)
        self.assertIn("Xr0 pin_r0_d pin_r0_e pin_r0_fast pin_r0_x vdd pulse_relay", text)
        self.assertIn("2180p 0.0 2220p 1.8", text)
        self.assertIn("2330p 0.0 2370p 1.8", text)
        self.assertIn("2530p 1.8 2570p 0.0", text)
        self.assertIn("2780p 1.8 2820p 0.0", text)
        stage, = meta["stages"]
        self.assertEqual((stage["eval_open_ps"], stage["eval_close_ps"]), (1350, 1550))
        self.assertEqual(stage["pulses"], [dict(name="r0", d="pin_r0_d", e="pin_r0_e",
                                                 fast="pin_r0_fast", x="pin_r0_x",
                                                 output="sum0", values=[1])])
        self.assertEqual(meta["outputs"], {"sum0": [1]})

    def test_relay_preserves_extracted_capacitance(self):
        with TemporaryDirectory() as tmp:
            route = Path(tmp)
            dest = route / "dest"
            dest.mkdir()
            model = route / "pulse_relay.spice"
            model.write_text(".subckt pulse_relay D E FAST X vdd\n"
                             "X0 X D 0 0 sky130_fd_pr__nfet_01v8 l=0.15 w=0.65\n"
                             "C0 X E 0.1f\n.ends\n")
            spice.stage_relay(dest, route, hd.digest(model))
            translated = (dest / model.name).read_text()
            self.assertIn("M0 X D 0 0 sky130_fd_pr__nfet_01v8__model", translated)
            self.assertIn("C0 X E 0.1f", translated)
            with self.assertRaisesRegex(ValueError, "stale pulse relay"):
                spice.stage_relay(dest, route, "stale")

    def test_coupled_latch_and_output(self):
        names, wires, stats = spice.wiring(DESIGN, NETS, SPEF)
        self.assertEqual(stats["coupling_caps"], 1)
        self.assertIn("Crc0 pin_l0_d pin_l0_gate 1f", wires)
        self.assertIn("Rrc2 pin_l0_q sum0 9", wires)
        ports = {"dlxtp_1": "D GATE VGND VNB VPB VPWR Q".split()}
        schedule = dict(period_ps=1000, width_ps=300, phases_ps=[1200], guard_ps=25,
                        stages=[dict(min_leaf_ps=200, q_late_ps=150, min_high_ps=240)])
        words = [1, 0, 1]
        expected = [mapping.evaluate(DESIGN, word) for word in words]
        text, meta = spice.deck(DESIGN, schedule, words, ports, names, wires, expected, "tt", 10)
        self.assertIn("Xl0 pin_l0_d pin_l0_gate 0 0 vdd vdd pin_l0_q dlxtp_1", text)
        self.assertIn("1985p 1.8 2015p 0.0", text)
        self.assertIn("2180p 0.0 2220p 1.8", text)
        self.assertIn("2480p 1.8 2520p 0.0", text)
        self.assertIn("Cout0 sum0 0 6f", text)
        self.assertIn(".save i(vdd)", text)
        self.assertIn("tran 10p 5500p 0 10p", text)
        stage, = meta["stages"]
        self.assertEqual(stage["latches"], [dict(name="l0", d="pin_l0_d", gate="pin_l0_gate",
                                                  q="pin_l0_q", output="sum0", values=words)])
        self.assertEqual(stage["min_leaf_ps"], 200)
        for pin in ("phase0", "pin_l0_d", "pin_l0_gate", "pin_l0_q", "sum0"):
            self.assertIn(f"v({pin})", text)

    def test_reject_stale_pin_and_unpaired_coupling(self):
        with self.assertRaisesRegex(ValueError, "pin mismatch"):
            spice.wiring(DESIGN, NETS, SPEF.replace("*4:D I", "*4:Q I"))
        with self.assertRaisesRegex(ValueError, "coupling records disagree"):
            spice.wiring(DESIGN, NETS, SPEF.replace("*4:GATE *4:D", "*4:GATE a0"))

    def test_pass_device_substitution(self):
        with TemporaryDirectory() as tmp, patch.object(hd, "CACHE", Path(tmp)):
            label = hd.PREFIX + "dlxtp_1"
            path = hd.CACHE / (label + ".spice")
            sizes = [("special_nfet_01v8", 360)] * 3 + [("nfet_01v8", 420)] * 4
            sizes += [("nfet_01v8", 650)] * 2 + [("pfet_01v8_hvt", 420)] * 3
            sizes += [("pfet_01v8_hvt", 640)] * 4 + [("pfet_01v8_hvt", 1000)] * 2
            body = "".join(f"X{i} D GATE Q VNB {hd.PR}{kind} w={width}000u l=150000u\n"
                           for i, (kind, width) in enumerate(sizes))
            text = f".subckt {label} D GATE VGND VNB VPB VPWR Q\n{body}.ends\n"
            path.write_text(text)
            _, cell = spice.translate_latch()
            self.assertEqual(cell.count("sky130_fd_pr__nfet_01v8__model w=0.36 l=0.15"), 3)
            path.write_text(text.replace("360000u", "420000u", 1))
            with self.assertRaisesRegex(ValueError, "unexpected pass device"):
                spice.translate_latch()
