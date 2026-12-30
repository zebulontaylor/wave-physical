"""Exercise compiler-generated HD interfaces without simulation or layout tools."""

from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from surfing.compile import emit
from surfing.compile_io import bench, bursts, check, clocking, interface as io
from surfing.wires.build import macro_text


def wires(width):
    """Expose the first pair twice, once inverted. Reverse the remaining output order."""
    ids = list(range(width))
    outputs = [width, *reversed(range(width, 2 * width))]
    return dict(
        name="test",
        inputs=ids,
        depth=1,
        outputs=outputs,
        output_invert=[True] + [False] * width,
        nodes=[dict(id=i + width, level=1, op="sbuf", args=[i], invert=[False]) for i in ids],
    )


def rows(g):
    return [(w, emit.evaluate(g, w)[1]) for w in (0, (1 << len(g["inputs"])) - 1, 1)]


class Interface(unittest.TestCase):
    def test_duplicate_pairs_share_one_latch(self):
        g = dict(
            name="copy",
            inputs=[0, 1, 2],
            input_bits=[0, 0, 1],
            outputs=[3, 4],
            launch=["a", "b"],
            capture=["c", "d"],
            output_invert=[False, False],
            depth=1,
            nodes=[
                dict(id=3, op="sand", args=[0, 2], level=1, invert=[False, False]),
                dict(id=4, op="sxor", args=[1, 2], level=1, invert=[False, False]),
            ],
        )
        d = bench.design(g, [(0, 0), (3, 1)])
        self.assertEqual(d["input_width"], 2)
        self.assertEqual(d["groups"], [[0, 1], [2]])
        self.assertEqual(d["tx_bits"], [0, 1])
        self.assertIn("Xtx0 pin_xtx0_d f0 t0 n0 t1 n1 vdd surf_tx2", d["deck"])
        self.assertNotIn("Vext2 ", d["deck"])
        self.assertNotIn("Xl2 ", d["deck"])
        self.assertIn("Xl1 ", d["deck"])

    def test_broader_bursts(self):
        for top, spec in bursts.run_path(str(bursts.EXAMPLES))["BURSTS"].items():
            inputs, outputs, reference, _, prior = spec
            train, holdout = bursts.vectors(top)
            first = {int(w.split()[0], 16) for w in train.splitlines()}
            second = {int(w.split()[0], 16) for w in holdout.splitlines()}
            self.assertEqual(len(train.splitlines()), 12)
            self.assertEqual(len(second), 8)
            self.assertFalse((first | set(prior)) & second)
            extra = bursts.transitions(top)
            for encoded in (train, extra):
                words, answers = zip(*([int(x, 16) for x in ln.split()] for ln in encoded.splitlines()))
                self.assertTrue(bursts.both_edges(words, inputs))
                self.assertTrue(bursts.both_edges(answers, outputs))
                self.assertEqual(answers, tuple(reference(w) for w in words))
            self.assertEqual(len(set(words) - first - second - set(prior)), 8)

    def test_spines_and_uneven_widths(self):
        for n in (1, 8, 9, 33, 65):
            with self.subTest(inputs=n):
                g = wires(n)
                d = emit.design(g, rows(g))
                core = io.core(d)
                before = deepcopy(core)
                a = io.attach(d, core)
                self.assertEqual(core, before)
                net = a["graph"]
                self.assertEqual(net["branches"], core["branches"])
                self.assertEqual(
                    set(net["ports"]),
                    {"clear", "clk"} | {f"ext{i}" for i in range(n)} | {f"out{i}" for i in range(n + 1)},
                )
                self.assertEqual(len(a["banks"]["spine"]), (n + 31) // 32)
                self.assertEqual(len(a["banks"]["launch"]), (n + 7) // 8)
                self.assertEqual(len(a["banks"]["capture"]), (n + 4) // 4)
                added = set(net["cells"]) - core["cells"].keys()
                self.assertEqual(
                    Counter(i for lists in a["banks"].values() for group in lists for i in group),
                    Counter(added),
                )
                self.assertEqual(a["devices"]["xrx0"], f"Xrx0 n{n} t{n} clear q0 vdd surf_rx")
                self.assertEqual(a["devices"][f"xrx{n}"], f"Xrx{n} t{n} n{n} clear q{n} vdd surf_rx")
                self.assertEqual(net["cells"]["xl0"][1]["D"], "neg0")
                self.assertEqual(net["cells"]["xtx0"][1]["d"], "d0")
                self.assertEqual(net["cells"]["xboost0"][1]["A"], "lat0")
                self.assertEqual(net["cells"]["xboost0"][1]["Y"], "d0")
                for k in range(net["spines"]):
                    self.assertEqual(
                        set(net["nets"][f"spine{k}"]), {f"xspine{k}:Y", f"xb{k}_0:a", f"xb{k}_neg0:in"}
                    )
                self.assertTrue(
                    all(
                        term == "clk" or net["cells"][term.split(":")[0]][0] == "clkbuf_4"
                        for term in net["nets"]["clk"]
                    )
                )
                for i in range(n + 1):
                    kind, pins = net["cells"][f"xout{i}"]
                    self.assertEqual((kind, pins["D"], pins["Q"]), ("dfxtp_1", f"q{i}", f"out{i}"))
                    self.assertLessEqual(len(net["nets"][pins["CLK"]]), 3)
                    leaf = pins["CLK"]
                    self.assertEqual(net["cells"]["x" + leaf][0], "clkinv_2")
                    self.assertEqual(net["cells"]["x" + leaf + "b"][0], "clkinv_4")
                self.assertEqual(
                    net["deck_sha256"],
                    sha256(("\n".join(a["devices"].values()) + "\n").encode()).hexdigest(),
                )

    def test_invalid_core(self):
        g = wires(3)
        d = emit.design(g, rows(g))
        for key in ("cells", "physical_kinds", "branches", "nets", "counts", "ports"):
            core = io.core(d)
            core[key].pop(next(iter(core[key])))
            with self.subTest(key=key), self.assertRaises(ValueError):
                io.attach(d, core)

    def test_vector_independent_wiring(self):
        g = wires(6)
        first = emit.design(g, rows(g))
        second = emit.design(g, rows(g)[::-1], corner="ff")
        core = io.core(first)
        self.assertEqual(io.attach(first, core), io.attach(second, core))

    @unittest.skipUnless(os.environ.get("SKY130HD"), "set SKY130HD for full LEF checks")
    def test_hd_sites(self):
        lef = (Path(os.environ["SKY130HD"]) / "sky130hd_std_cell.lef").read_text()
        for kind, sites in io.SITES.items():
            macro = macro_text(lef, io.HD + kind)
            width, height = map(float, re.search(r"SIZE\s+(\S+)\s+BY\s+(\S+)", macro).groups())
            self.assertAlmostEqual(width, sites * 0.46)
            self.assertEqual(height, 2.72)
            self.assertIn("SITE unithd ;", macro)
            self.assertTrue(set(io.PINS[kind]) <= set(re.findall(r"\bPIN (\w+)", macro)))


class Bench(unittest.TestCase):
    def test_clock_load_and_missing_pulse(self):
        g = wires(3)
        d = bench.design(g, rows(g))
        time = list(range(0, 6001, 5))
        count = len(d["source"]["words"])
        pulse = []
        for t in time:
            cycle, offset = divmod(t - 160, 720)
            pulse.append(
                1.8 * max(0, min(1, offset / 80, (440 - offset) / 80)) if 0 <= cycle < count else 0
            )
        volts = {}
        for group, nets in d["clock_paths"].items():
            signal = [1.8 - v for v in pulse] if group.endswith("_inv") else pulse
            for row in nets:
                for pin in [row["net"], *row["sinks"]]:
                    volts[pin] = signal
        self.assertTrue(clocking.measure(d, time, volts)["passed"])
        volts["pin_xout0_clk"] = [0] * len(time)
        d["clock_paths"]["launch"][0]["wire_ff"] = 5000
        failed = clocking.measure(d, time, volts)
        self.assertFalse(failed["passed"])
        self.assertIn("launch", failed["failures"])
        self.assertIn("capture/sinks", failed["failures"])

    def test_control_and_named_pins(self):
        g = wires(9)
        for c in ("tt", "ss", "ff"):
            d = bench.design(g, rows(g), c)
            period = emit.PERIOD_PS[c]
            self.assertEqual(d["cycles"], 2)
            self.assertEqual(d["useful"], 3)
            self.assertEqual(d["source"]["words"], [0, 511, 1, 1, 1, 1])
            self.assertEqual(d["data_offset_ps"], -(period // (3 if c == "ss" else 5)))
            rise = 1200 if c == "ss" else 200
            self.assertEqual(d["source"]["rise_ps"], rise)
            self.assertIn(f"Vclk clk 0 PWL(0 0\n+ {rise - 40}p 0 {rise + 40}p", d["deck"])
            self.assertIn(f"100p {d['supply_v']} 130p 0)", d["deck"])
            self.assertIn(f".tran {d['step_ps']}p {d['source']['stop_ps']}p", d["deck"])
            self.assertEqual(d["read_delay_ps"], period + period // 4)
            self.assertEqual(d["annotation"]["mode"], "estimated")
            net = d["deck"]
            self.assertNotRegex(net, r"(?m)^(?:Vd|Cq)\d+ ")
            self.assertIn("Xtx0 pin_xtx0_d f0 t0 n0 vdd surf_tx", net)
            self.assertIn("Xl0 pin_xl0_d pin_xl0_gate_n 0 0 vdd vdd lat0 dlxtn_1", net)
            self.assertIn("Xout9 pin_xout9_clk pin_xout9_d 0 0 vdd vdd pin_xout9_q dfxtp_1", net)
            self.assertIn("Cout9 out9 0 6f", net)
            parts = [s.lower().split() for s in net.splitlines() if s.startswith(("X", "C", "R", "V"))]
            self.assertEqual(len(parts), len({r[0] for r in parts}))
            wires_to = {r[2]: r[1] for r in parts if r[0].startswith("r")}
            self.assertEqual(wires_to["pin_xout9_d"], "q9")
            self.assertEqual(wires_to["out9"], "pin_xout9_q")
            self.assertEqual(wires_to["pin_xtx8_d"], "d8")
            self.assertEqual(wires_to["pin_xb0_0_a"], "spine0")
            self.assertEqual(len(d["capture_q"]), 10)

    def test_reject_unregistered_route(self):
        g = wires(3)
        with TemporaryDirectory() as temp:
            path = Path(temp)
            (path / "graph.json").write_text(json.dumps(io.core(emit.design(g, rows(g)))))
            with self.assertRaisesRegex(ValueError, "different registered circuit"):
                bench.design(g, rows(g), route=path)

    def test_invalid_schedule(self):
        g = wires(2)
        for params in (
            dict(capture=0),
            dict(period=130),
            dict(read_ps=0),
            dict(read_ps=2000),
            dict(drain=1),
            dict(high_ps=80),
            dict(high_ps=640),
        ):
            with self.subTest(params=params), self.assertRaises(ValueError):
                bench.design(g, rows(g), **params)

    def test_long_period_and_one_drain(self):
        g = wires(3)
        d = bench.design(g, rows(g), period=7000, high_ps=380, capture=1, drain=1, read_ps=1000)
        self.assertEqual(d["source"]["words"], [0, 7, 1, 1])
        self.assertEqual(d["high_ps"], 380)
        self.assertIn("+ 160p 0 240p 1.8 540p 1.8 620p 0", d["deck"])
        self.assertEqual(d["source"]["stop_ps"], 200 + 3 * 7000 + 1440)

    def test_early_input_aperture(self):
        g = wires(1)
        d = bench.design(g, rows(g), period=8000, high_ps=380, phase_ps=-7381, capture=1, drain=1)
        self.assertIn("779p 0.0 859p 1.8", d["deck"])
        roots = [200 + i * 8000 for i in range(4)]
        time = list(range(0, 27000, 5))
        pulse = [1.8 * any(r + 200 <= t < r + 550 for r in roots) for t in time]
        volts = {p: pulse for p in d["roots"] + ["f0"]}
        for at, ok in ((880, True), (730, False)):
            volts["pin_xtx0_d"] = [1.8 * (t >= at) for t in time]
            measured = check.input_check(d, time, volts, roots)
            self.assertEqual(not measured["failures"], ok)
            self.assertEqual(measured["launch_10pct_delay_ps"], [195.5, 195.5])


if __name__ == "__main__":
    unittest.main()
