"""Check isolated HD combinational truth tables and edge-triggered storage."""

from bisect import bisect_left
from itertools import product
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from surfing.reference import hd
from surfing.tile import run
from surfing.tile.trace import read_raw

CELLRC = [hd.HERE.parents[1] / "pvt/cellrc" / f"{name}.spice"
          for name in ("monitor", "oscillator", "clock", "tile")]


def stage(dest, corner, cellrc):
    """Keep the HD pin order and lumped antenna diodes for both cell views."""
    ports = hd.stage(dest, corner)
    if cellrc:
        path = dest / "hd.spice"
        diode, = re.findall(r"^\.subckt diode_2 .*?^\.ends$", path.read_text(), re.M | re.S)
        copies = [view.read_text() for view in CELLRC] + [diode]
        headers = re.findall(r"^\.subckt (\S+) (.+)$", "\n".join(copies), re.M)
        actual = {name: pins.split() for name, pins in headers}
        if len(actual) != len(headers) or any(actual.get(n) != p for n, p in ports.items()):
            raise ValueError("inconsistent extracted HD cell pins")
        path.write_text("\n".join([hd.hvt_models(corner), *copies, ""]))
    return ports


def preamble(corner, operating_point=None):
    vdd, temp = operating_point or run.CORNERS[corner][:2]
    return ["SKY130 HD transistor reference", ".option scale=1u klu", f".temp {temp}",
            ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
            '.include "models.spice"', '.include "hd.spice"', f"Vdd vdd 0 {vdd}"]


def truth(name, x):
    family = name.split("_")[0]
    if family in ("inv", "bufinv", "clkinv", "clkinvlp"):
        return 1-x[0]
    if family in ("clkbuf", "clkdlybuf4s25", "dlygate4sd3"):
        return x[0]
    if family == "and2":
        return all(x)
    if family == "nand2":
        return not all(x)
    if family == "nor2":
        return not any(x)
    if family in ("xor2", "xnor2"):
        return (x[0] == x[1]) == (family == "xnor2")
    if family == "a22oi":
        return not (all(x[:2]) or all(x[2:]))
    if family == "o22ai":
        return not (any(x[:2]) and any(x[2:]))
    raise ValueError(name)


def check(corner, *, reuse=False, dest=None, operating_point=None, cellrc=False):
    dest = dest or hd.BUILD / f"cells_{corner}"
    vdd, temp = operating_point or run.CORNERS[corner][:2]
    if reuse:
        with TemporaryDirectory() as tmp:
            ports = stage(Path(tmp), corner, cellrc)
            for name in ("models.spice", "hd.spice"):
                if hd.digest(Path(tmp)/name) != hd.digest(dest/name):
                    raise ValueError(f"changed cell models in {dest}")
    else:
        ports = stage(dest, corner, cellrc)
    period = dict(tt=2000, ff=1500, ss=8000)[corner]
    times = [200+i*period for i in range(4)]
    stop = times[-1]+period
    deck = preamble(corner, operating_point) + run.stimuli([0], [0, 1, 0, 1], times, period, vdd)
    expected = {}
    for name, pins in ports.items():
        if name == "diode_2":
            continue
        if name.startswith("dfxtp_"):
            node = "q_" + name
            deck.extend([f"X{node} clk d0 0 0 vdd vdd {node} {name}", f"C{node} {node} 0 6f"])
            expected[node] = [0, 1, 0, 1]
            continue
        for values in product((0, 1), repeat=pins.index("VGND")):
            node = f"test_{len(expected)}"
            actual = " ".join("vdd" if v else "0" for v in values)
            deck.append(f"X{node} {actual} 0 0 vdd vdd {node} {name}")
            expected[node] = [truth(name, values)]*len(times)
    deck.extend([".save " + " ".join(f"v({n})" for n in expected),
                 ".control", "set num_threads=1", f"tran 10p {stop}p 0 10p",
                 "write trace.raw all", "quit", ".endc", ".end", ""])
    source = "\n".join(deck)
    if reuse:
        if (dest / "run.sp").read_text() != source:
            raise ValueError("cell check deck changed")
    else:
        (dest / "run.sp").write_text(source)
        run.simulate(dest)
    t, traces = read_raw(dest / "trace.raw", stop)
    for node, values in expected.items():
        for start, want in zip(times, values, strict=True):
            # D changes at 80% of each period. Q must hold until the next rise.
            section = traces[node][bisect_left(t, start+.65*period):bisect_left(t, start+.95*period)]
            if not section or (min(section) < .9*vdd if want else max(section) > .1*vdd):
                raise ValueError(f"unexpected cell value {node} at {start} ps")
    return dict(combinational_rows=len(expected)-2, dff_bits=8, deck_sha256=hd.digest(dest/"run.sp"),
                trace_sha256=hd.digest(dest/"trace.raw"))
