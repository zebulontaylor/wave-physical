from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from models import generate


PREFIX = "sky130_fd_sc_hd__"


def cell(name, inputs, output, function, arcs, ff=False):
    lines = [f'    cell ("{PREFIX}{name}") {{']
    if ff:
        lines.extend(['        ff ("IQ","IQ_N") {', '            clocked_on : "CLK";',
                      '            next_state : "D";', '        }'])
    for pin in inputs:
        lines.extend([f'        pin ("{pin}") {{', '            direction : "input";', '        }'])
    if output:
        lines.extend([f'        pin ("{output}") {{', '            direction : "output";',
                      f'            function : "{function}";', '            internal_power () {',
                      '                related_pin : "A";', '            }'])
        timing = "rising_edge" if ff else "combinational"
        for pin, sense in arcs:
            lines.extend(['            timing () {', f'                related_pin : "{pin}";',
                          f'                timing_sense : "{sense}_unate";',
                          f'                timing_type : "{timing}";', '            }'])
        lines.append('        }')
    return "\n".join([*lines, '    }', ''])


class ModelsTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.lib = Path(temp.name) / "test.lib"

    def generate(self, text, *names):
        self.lib.write_text(text)
        return generate(self.lib, {PREFIX + name for name in names})

    def test_parity_conditions_follow_arc_sense_and_pin(self):
        cases = [
            ("xor2_1", "AB", "X", "(A&!B) | (!A&B)"),
            ("xnor2_1", "AB", "Y", "(!A&!B) | (A&B)"),
            ("xor3_1", "ABC", "X", "(A&!B&!C) | (!A&B&!C) | (!A&!B&C) | (A&B&C)"),
            ("xnor3_1", "ABC", "X", "(!A&!B&!C) | (A&B&!C) | (A&!B&C) | (!A&B&C)"),
        ]
        for name, inputs, output, function in cases:
            with self.subTest(name=name):
                arcs = [(pin, sense) for sense in ("negative", "positive") for pin in inputs]
                text = cell(name, inputs, output, function, arcs)
                tagged, model = self.generate(text, name)
                labels = re.findall(r'sdf_cond : "(.*?)";', tagged)
                self.assertEqual(len(labels), len(arcs))
                self.assertEqual(model.count("=>"), len(arcs))
                for (pin, sense), label in zip(arcs, labels):
                    others = inputs.replace(pin, "")
                    even = sense == ("negative" if name.startswith("xnor") else "positive")
                    if len(others) == 1:
                        expected = f"{others} == 1'b{0 if even else 1}"
                    else:
                        expected = (" == " if even else " != ").join(others)
                    self.assertEqual(label, expected)
                    self.assertIn(f"if ({label}) ({pin} => {output}) = (1, 1);", model)
                self.assertEqual(re.sub(r'\n +sdf_cond : ".*?";', '', tagged), text)

    def test_inverting_mux_select_senses(self):
        text = cell("mux2i_1", ["A0", "A1", "S"], "Y", "(!A0&!S) | (!A1&S)",
                    [("A0", "negative"), ("A1", "negative"), ("S", "negative"), ("S", "positive")])
        tagged, model = self.generate(text, "mux2i_1")
        labels = re.findall(r'sdf_cond : "(.*?)";', tagged)
        self.assertEqual(labels, ["A0 == 1'b0 && A1 == 1'b1", "A0 == 1'b1 && A1 == 1'b0"])
        for label in labels:
            self.assertIn(f"if ({label}) (S => Y)", model)
        self.assertEqual(model.count("=>"), 4)

    def test_clock_loads_delay_and_mixed_input_polarities(self):
        text = (cell("diode_2", ["DIODE"], None, None, [])
                + cell("clkinv_4", ["A"], "Y", "(!A)", [("A", "negative")])
                + cell("dlygate4sd3_1", ["A"], "X", "(A)", [("A", "positive")])
                + cell("nand2b_1", ["A_N", "B"], "Y", "(A_N) | (!B)",
                       [("A_N", "positive"), ("B", "negative")]))
        tagged, model = self.generate(text, "clkinv_4", "diode_2", "dlygate4sd3_1", "nand2b_1")
        self.assertEqual(tagged, text)
        self.assertTrue(model.startswith("`timescale 1ps/1fs"))
        self.assertIn("diode_2(input DIODE);\nendmodule", model)
        self.assertIn("assign Y = (!A);", model)
        self.assertIn("assign X = (A);", model)
        self.assertIn("assign Y = (A_N) | (!B);", model)
        self.assertEqual(model.count("= (1, 1);"), 4)

    def test_flop_requires_rising_clock_and_no_enable(self):
        text = cell("dfxtp_1", ["CLK", "D"], "Q", "IQ", [("CLK", "non")], ff=True)
        tagged, model = self.generate(text, "dfxtp_1")
        self.assertEqual(tagged, text)
        self.assertIn("always @(posedge CLK) sample <= D;", model)
        self.assertIn("(posedge CLK => (Q : D)) = (1, 1);", model)
        for bad in (text.replace("rising_edge", "falling_edge"), text.replace('"D";', '"D&EN";')):
            with self.assertRaisesRegex(ValueError, "dfxtp_1"):
                self.generate(bad, "dfxtp_1")

    def test_reject_missing_duplicate_or_preconditioned_arcs(self):
        arcs = [(pin, sense) for pin in "AB" for sense in ("positive", "negative")]
        for bad in (arcs[:-1], arcs + arcs[:1], [("C", "positive"), *arcs[1:]]):
            with self.subTest(arcs=bad), self.assertRaisesRegex(ValueError, "timing arc"):
                self.generate(cell("xor2_1", "AB", "X", "(A&!B) | (!A&B)", bad), "xor2_1")
        text = cell("xor2_1", "AB", "X", "(A&!B) | (!A&B)", arcs)
        with self.assertRaisesRegex(ValueError, "timing arc"):
            self.generate(text.replace("timing () {", 'timing () { when : "B";'), "xor2_1")

    def test_reject_unsupported_cell_only_if_requested(self):
        text = (cell("clkbuf_4", ["A"], "X", "(A)", [("A", "positive")])
                + cell("mux2_1", ["A0", "A1", "S"], "X", "(A0&!S) | (A1&S)", []))
        tagged, model = self.generate(text, "clkbuf_4")
        self.assertEqual(tagged, text)
        self.assertNotIn("mux2_1", model)
        for name in ("mux2_1", "missing_1"):
            with self.assertRaisesRegex(ValueError, name):
                self.generate(text, name)
