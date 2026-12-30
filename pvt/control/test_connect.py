from decimal import Decimal
import unittest

from connect import connect


def fragment(sensor):
    clk, direction = ("clk", "I") if sensor else ("ref_clk", "O")
    other = "O" if sensor else "I"
    signals = [(clk, "I"), ("probe", direction), ("taps[0]", other)]
    records = ['*DATE "test"', '*DESIGN_FLOW "PIN_CAP NONE"', "*C_UNIT 1 PF", "*R_UNIT 1 OHM",
               "*NAME_MAP", f"*1 {clk}", "*2 probe", "*3 taps[0]", "*4 ff", "*PORTS"]
    records.extend(f"{name} {d}" for name, d in signals)
    for i, (name, d) in enumerate(signals, 1):
        inv = "I" if d == "O" else "O"
        records += [f"*D_NET *{i} 0.002", "*CONN", f"*P {name} {d}", f"*I *4:P{i} {inv}",
                    "*CAP", f"1 {name} 0.001", f"2 *{i}:8 0.001", "*RES",
                    f"1 {name} *{i}:8 2", f"2 *{i}:8 *4:P{i} 4", "*END"]
    return "\n".join(records) + "\n"


class ConnectionTest(unittest.TestCase):
    def test_join_leaves_both_rc_branches(self):
        pair = connect(fragment(False), fragment(True), width=1)
        ports, *nets = pair.split("*PORTS\n")[1].split("*D_NET ")
        self.assertEqual(ports, "ref_clk I\n")
        self.assertEqual(len(nets), 3)
        for i, net in enumerate(nets):
            self.assertEqual(Decimal(net.split()[1]), Decimal("0.005" if i else "0.004"))
            self.assertIn(":8 ", net)
            self.assertIn(":1000008 ", net)
            self.assertEqual(net.count("*I "), 2)
            self.assertEqual(net.count(":2000001 15"), int(i != 0))

    def test_reject_mismatched_units_or_ports(self):
        for bad in (fragment(True).replace("*C_UNIT 1 PF", "*C_UNIT 1 FF"),
                    fragment(True).replace("probe I", "probe O"),
                    fragment(True).replace("taps[0]", "taps[1]")):
            with self.assertRaises(ValueError):
                connect(fragment(False), bad, width=1)
