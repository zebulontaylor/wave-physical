"""Exercise graph-to-cell wiring and rejection of corrupt voltage streams."""

from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from surfing.compile.check import audit, launch_timing, measure
from surfing.compile.diagnostics import trigger
from surfing.compile.emit import design, evaluate, layout, metadata, vectors


def example():
    # Both inversions cancel in the settled result.
    return dict(name="example", inputs=[0, 1], depth=1, outputs=[2], output_invert=[True],
                nodes=[dict(id=2, level=1, op="sxor", args=[0, 1], invert=[True, False])])


ROWS = [(0, 0), (1, 1), (2, 1), (3, 0)]


class Connections(unittest.TestCase):
    def test_inversions_and_masters(self):
        for folded in (True, False):
            d = layout(design(example(), ROWS, folded=folded))
            self.assertIn("Xg2 n0 t0 t1 n1 f2 t2 n2 vdd sxor", d["deck"])
            self.assertIn("Xrx0 n2 t2 clear q0 vdd surf_rx", d["deck"])
            self.assertIn("Xb0_neg0 clk b0_neg0 vdd inv_055", d["deck"])
            self.assertIn("Xb0_clk4 b0_neg3 b0_clk4 vdd inv_095", d["deck"])
            self.assertEqual(d["deck"].count("Vclk "), 1)
            self.assertNotIn("Cpad", d["deck"])
            self.assertEqual(d["pins"]["outputs"], [["n2", "t2"]])

    def test_multi_spine(self):
        inputs = list(range(33))
        g = dict(name="fan", inputs=inputs, depth=1, outputs=[k+33 for k in inputs],
                 output_invert=[False]*33, nodes=[
                     dict(id=i+33, level=1, op="sbuf", args=[i], invert=[False]) for i in inputs])
        d = design(g, [(0, 0), (1, 1)])
        self.assertEqual(len(d["pins"]["spines"]), 2)
        self.assertEqual(d["deck"].count("Vclk "), 1)
        self.assertEqual(sum(line.startswith("Xb") and " clk " in line
                             for line in d["deck"].splitlines()), 4)

    def test_shared_transmitter_timing(self):
        # Bits 0 and 1 of the result both consume physical copies of input A.
        g = dict(name="split", inputs=[0, 1, 2], input_bits=[0, 0, 1], launch=["a", "b"],
                 depth=1, outputs=[3, 4], output_invert=[False, False], nodes=[
                     dict(id=3, level=1, op="sand", args=[0, 2], invert=[False, False]),
                     dict(id=4, level=1, op="sxor", args=[1, 2], invert=[False, False])])
        rows = [(0, 0), (3, 1), (1, 2), (2, 2)]
        d = layout(design(g, rows))
        self.assertEqual(launch_timing(d), {0: "f0", 1: "f0", 2: "f2"})
        self.assertEqual(metadata(d)["tx_bits"], [0, 1])
        self.assertIn("Xtx0 d0 f0 t0 n0 t1 n1 vdd surf_tx2", d["deck"])
        self.assertIn("Xtx1 d1 f2 t2 n2 vdd surf_tx", d["deck"])
        self.assertEqual([evaluate(g, w)[1] for w in range(4)], [0, 2, 2, 1])
        with self.assertRaisesRegex(ValueError, "width"):
            design(g, [(4, 0), (0, 0)])
        for ids in ([0, 2, 2], [0, 1, 0], [False, 0, 1], [0, 1]):
            with self.subTest(ids=ids), self.assertRaisesRegex(ValueError, "consecutive pairs"):
                design(dict(g, input_bits=ids), rows)
        with self.assertRaisesRegex(ValueError, "logical input bit"):
            launch_timing(dict(d, tx_bits=[1, 0]))
        with self.assertRaisesRegex(ValueError, "grouping"):
            launch_timing(dict(d, groups=[[0, 1], [1]]))

    def test_receiver_lead_only_relaxes_the_last_edge(self):
        # The level-one pair drives a receiver and a relay. Another
        # output needs two more levels before it reaches its receiver.
        g = dict(name="early", inputs=[0], depth=3, outputs=[1, 3],
                 capture_lead=2, output_invert=[False, True], nodes=[
                     dict(id=i, level=i, op="sbuf", args=[i-1], invert=[False])
                     for i in range(1, 4)])
        rows = [(0, 2), (1, 1)]
        d = layout(design(g, rows))
        self.assertEqual(d["pins"]["outputs"], [["t1", "n1"], ["n3", "t3"]])
        self.assertIn("Cwiret1 t1 0 3f", d["deck"])
        for lead in (-1, 0, 1, 3, True):
            with self.subTest(lead=lead), self.assertRaises(ValueError):
                design(dict(g, capture_lead=lead), rows)
        with self.assertRaises(ValueError):
            design(dict(g, outputs=[0, 3]), rows)
        cross = deepcopy(g)
        cross["nodes"][2]["args"] = [1]
        with self.assertRaisesRegex(ValueError, "non-unit"):
            design(cross, rows)

    def test_tapering_banks(self):
        # The last level has a single receiver even though 32 spines
        # span the 1,024-bit input bank. Exercise unloaded tap handling.
        inputs = list(range(1024))
        bank, nodes = inputs, []
        for level in range(1, 11):
            next_bank = []
            for a, b in zip(bank[::2], bank[1::2], strict=True):
                i = len(inputs)+len(nodes)
                nodes.append(dict(id=i, level=level, op="sxor",
                                  args=[a, b], invert=[False, False]))
                next_bank.append(i)
            bank = next_bank
        g = dict(name="tree", depth=10, inputs=inputs, nodes=nodes,
                 outputs=bank, output_invert=[False])
        d = layout(design(g, [(0, 0), (1, 1)]))
        self.assertEqual(len(d["pins"]["spines"]), 32)
        self.assertEqual(len(d["physical_kinds"]), 4094)
        self.assertEqual(d["deck"].count(" vdd surf_tap_240\n"), 352)
        self.assertNotIn("Cpad", d["deck"])

    def test_waveform_controls(self):
        original = design(example(), ROWS)
        d = design(example(), ROWS, high_ps=400, offset_ps=-50, tail_cycles=8)
        self.assertEqual(original["physical_kinds"], d["physical_kinds"])
        self.assertEqual(d["source"]["stop_ps"], 200 + 11*720)
        self.assertIn("585.0p 1.8 615.0p 0", d["deck"])
        self.assertIn("855p 0.0 885p 1.8", d["deck"])
        for invalid in (dict(high_ps=30), dict(high_ps=690), dict(offset_ps=-360), dict(tail_cycles=4)):
            with self.assertRaises(ValueError):
                design(example(), ROWS, **invalid)

    def test_early_branches(self):
        stats = {}
        args = [(100, 70, 0), (130, 80, 0), (120, 60, 1)]
        for op in ("sand", "smaj"):
            trigger(stats, op, 3, 1, args[:2] if op == "sand" else args, (160, 30, 0), (110, 220))
        self.assertEqual(stats["sand"]["delay"]["ps"], 60)
        self.assertEqual(stats["smaj"]["delay"]["ps"], 30)
        self.assertEqual(stats["smaj"]["with_fast"]["ps"], 40)

    def test_graph_rejections(self):
        for item in ({"depth": 2}, {"output_invert": [1]}, {"outputs": [0]},
                     {"outputs": [2]*3, "output_invert": [True]*3}):
            with self.subTest(item=item), self.assertRaises(ValueError):
                design(dict(example(), **item), ROWS)
        for item in ({"level": 2}, {"id": 3}, {"op": "nand"}, {"args": [0, 0]},
                     {"args": [0, 1, 2]}, {"invert": [False]}):
            g = example()
            g["nodes"][0].update(item)
            with self.subTest(item=item), self.assertRaises(ValueError):
                design(g, ROWS)

    def test_vectors(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"burst.hex"
            path.write_text("00 00\n01 01\n02 01\n03 00\n")
            self.assertEqual(vectors(path), ROWS)
            path.write_text("X 00\n")
            with self.assertRaises(ValueError):
                vectors(path)
        for rows in ([(0, 0)], [(0, 1), (3, 1)], [(0, 0), (4, 1)]):
            with self.assertRaises(ValueError):
                design(example(), rows)

    def test_reject_aborted_endpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path/"run.log").write_text("run simulation(s) aborted\nNo. of Data Rows : 3225\n")
            with self.assertRaisesRegex(RuntimeError, "run.log"):
                measure({}, path)

    def test_all_cell_values(self):
        for op, arity, mask in (("sand", 2, 0x8), ("sbuf", 1, 0x2), ("sxor", 2, 0x6),
                                ("sxor3", 3, 0x96), ("smaj", 3, 0xe8)):
            g = dict(inputs=list(range(arity)), nodes=[dict(op=op, args=list(range(arity)),
                     invert=[False]*arity)], outputs=[arity], output_invert=[False])
            bits = sum(evaluate(g, x)[1] << x for x in range(1 << arity))
            self.assertEqual(bits, mask)


class Pulses(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        d = cls.d = layout(design(example(), ROWS))
        cls.time = list(range(0, d["source"]["stop_ps"]+1, 10))
        size = len(cls.time)
        high = d["supply_v"]
        values = cls.signals = {}

        def drive(pin, a, b):
            signal = values.setdefault(pin, [0.]*size)
            for k in range(a, b):
                signal[k] = high

        for j, (word, result) in enumerate(ROWS):
            root = 20 + 72*j
            drive("clk", root, root+36)
            values["clk"][root] = high/2
            for pin in ("b0_0", "b0_1", "f0", "f1", "f2"):
                delay = 23 if pin in ("b0_1", "f2") else 15
                drive(pin, root+delay, root+delay+15)
            for i, bit in enumerate((word & 1, word >> 1, 1-result)):
                start = root+(28 if i == 2 else 20)
                drive(("t" if bit else "n")+str(i), start, start+12)
        drive("d0", 99, 171)
        drive("d0", 243, size)
        drive("d1", 171, size)
        drive("q0", 128, 272)

    def test_read_and_wrong_index(self):
        good = audit(self.d, self.time, self.signals, 500)
        self.assertEqual(good["verdict"], "pass")
        self.assertEqual(good["coverage"]["driver_events"], 12)
        self.assertEqual(audit(self.d, self.time, self.signals, 1220)["errors"], {"q": 1})

    def test_explicit_clock_slots(self):
        roots = [200, 920, 1640, 2360]
        self.assertEqual(audit(self.d, self.time, self.signals, 500, roots=roots)["verdict"], "pass")
        for bad in (roots[:-1], [200, 919, 1640, 2360], [200, 920, 2360, 3080]):
            with self.subTest(roots=bad), self.assertRaises(ValueError):
                audit(self.d, self.time, self.signals, 500, roots=bad)

        def rejected(d, time, volts, edges):
            self.assertEqual(edges, roots)
            return {"failures": {"d0": "held input changed"}}

        r = audit(self.d, self.time, self.signals, 500, roots=roots, input_check=rejected)
        self.assertEqual(r["errors"], {"launch": 1})

    def test_repetition_still_requires_a_pulse(self):
        signals = deepcopy(self.signals)
        signals["n2"][192:204] = [0.]*12
        result = audit(self.d, self.time, signals, 500)
        self.assertEqual(result["errors"], {"driver": 1, "receiver": 1, "q": 1})
        self.assertTrue(all(row["bad_bits"] == 0 for row in result["q"]["samples"]))

    def test_static_and_requires_an_output_pulse_after_the_enabling_input(self):
        g = example()
        g["nodes"][0].update(op="sand", invert=[False, False])
        g["output_invert"] = [False]
        rows = [(word, int(word == 3)) for word, _ in ROWS]
        d = layout(design(g, rows, selection={2: "off"}))
        signals = deepcopy(self.signals)
        del signals["f2"]
        for pin in ("t2", "n2", "q0"):
            signals[pin] = [0.]*len(self.time)
        for index, (_, value) in enumerate(rows):
            start = 48 + 72*index
            signals["t2" if value else "n2"][start:start+12] = [1.8]*12
        signals["q0"][272:] = [1.8]*(len(self.time)-272)
        self.assertEqual(audit(d, self.time, signals, 500)["verdict"], "pass")
        signals["n2"][48:60] = [0.]*12
        self.assertIn("driver", audit(d, self.time, signals, 500)["errors"])
        signals["n2"][34:46] = [1.8]*12
        self.assertIn("causality", audit(d, self.time, signals, 500)["errors"])

    def test_routed_sinks_account_for_inversions(self):
        # Keep the same samples at both ends of the wire, then corrupt
        # one receiving pin while the driver and final Q stay correct.
        circuit = dict(self.d, annotation={"coupled": True})
        signals = dict(self.signals)
        aliases = {"xg2_at": "n0", "xg2_af": "t0", "xg2_bt": "t1", "xg2_bf": "n1",
                   "xrx0_one": "n2", "xrx0_zero": "t2", "xtx0_d": "d0", "xtx1_d": "d1"}
        signals.update({"pin_"+k: signals[v] for k, v in aliases.items()})
        result = audit(circuit, self.time, signals, 500)
        self.assertEqual(result["verdict"], "pass")
        self.assertEqual(result["quality"]["logic_inputs"]["groups"], 2)
        signals["pin_xg2_at"] = signals["t0"]
        self.assertEqual(audit(circuit, self.time, signals, 500)["errors"], {"logic_input": 1})

    def test_signal_errors(self):
        for pin, start, stop, level, kind in (
                ("t0", 10, 14, 1.8, "driver"), ("f1", 35, 50, 1.5, "timing"),
                ("n1", 52, 112, .3, "driver"), ("d0", 106, 111, 0, "launch"),
                ("q0", 60, 65, .3, "q")):
            signals = deepcopy(self.signals)
            signals[pin][start:stop] = [level]*(stop-start)
            with self.subTest(pin=pin):
                self.assertIn(kind, audit(self.d, self.time, signals, 500)["errors"])

    def test_individual_pulses_without_input_overlap(self):
        signals = deepcopy(self.signals)
        signals["n0"][40:52] = [0.]*12
        signals["n0"][54:66] = [1.8]*12
        self.assertEqual(audit(self.d, self.time, signals, 500)["errors"], {"overlap": 1})

    def test_single_low_sample_is_visible(self):
        signals = deepcopy(self.signals)
        signals["n1"][52:112] = [.3]*60
        signals["n1"][80] = .0
        diag = {}
        self.assertEqual(audit(self.d, self.time, signals, 500, diag)["verdict"], "pass")
        low = diag["driver"]["joint_low"]
        self.assertEqual((low["samples"], low["ps"]), (1, 0))


if __name__ == "__main__":
    unittest.main()
