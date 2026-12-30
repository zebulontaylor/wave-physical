"""Check the PE cut and its coupling model without OpenROAD or ngspice."""

import unittest

from int8.transient import wiring


NETS = {
    "i0": {"u1:Q": "output", "pe3_l0:D": "input"},
    "phase0": {"fast0_3": "output", "pe3_l0:FAST": "input"},
}
PINS = {"i0": "u1:Q", "phase0": "fast0_3", "l0:D": "pe3_l0:D", "l0:FAST": "pe3_l0:FAST"}
SPEF = """*DESIGN_FLOW "PIN_CAP NONE"
*DELIMITER :
*C_UNIT 1 PF
*R_UNIT 1 OHM
*NAME_MAP
*1 operand
*2 fast0[3]
*3 neighbor
*4 pe3_l0
*5 u1
*6 u2
*D_NET *1 0.006
*CONN
*I *5:Q O
*I *4:D I
*CAP
1 *4:D 0.001
2 *4:D *4:FAST 0.002
3 *6:D *4:D 0.003
*RES
1 *5:Q *4:D 5
*END
*D_NET *2 0.003
*CONN
*P fast0[3] I
*I *4:FAST I
*CAP
1 fast0[3] 0.001
2 *4:FAST *4:D 0.002
*RES
1 fast0[3] *4:FAST 6
*END
*D_NET *3 0.003
*CONN
*P neighbor I
*I *6:D I
*CAP
1 *6:D *4:D 0.003
*RES
1 neighbor *6:D 7
*END
"""


class CutTest(unittest.TestCase):
    def test_only_external_coupling_is_grounded(self):
        (_, wires, stats), loads = wiring(SPEF, NETS, PINS)
        self.assertEqual(loads, {"i0": 6., "phase0": 3.})
        self.assertEqual(stats["external_coupling_grounded_ff"], 3)
        self.assertEqual(stats["coupling_caps"], 1)
        self.assertEqual(stats["resistors"], 2)
        self.assertEqual([line.split()[1:] for line in wires if line.startswith("Crc")],
                         [["pin_l0_d", "pin_l0_fast", "2f"],
                          ["pin_l0_d", "0", "4f"], ["phase0", "0", "1f"]])

    def test_wrong_launch_pin(self):
        with self.assertRaisesRegex(ValueError, "pin mismatch"):
            wiring(SPEF.replace("*5:Q", "*5:D"), NETS, PINS)

    def test_missing_mirror_record(self):
        wrong = SPEF.replace("2 *4:FAST *4:D 0.002", "2 *4:FAST 0.002")
        with self.assertRaisesRegex(ValueError, "coupling records disagree"):
            wiring(wrong, NETS, PINS)


if __name__ == "__main__":
    unittest.main()
