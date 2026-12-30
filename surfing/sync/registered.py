"""Drive both register banks and the transistor pulse generator from one clock."""

import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.reference import hd
from surfing.pulses.sizing import tapered
from surfing.tile import run
from surfing.tile.run import graph, spine

BUILD = run.sweep.BUILD / "sync"
ADD = [0, 15, 15, 0, 1, 5, 3, 9, 8, 7, 2, 13, 14, 10, 11, 6, 4, 12]
WORDS = {"add2": ADD}
for name in ("dot4", "tile"):
    burst = run.analog(name)
    WORDS[name] = burst + [burst[-1]]
PERIODS = {"add2": {"tt": 700, "ff": 490, "ss": 2600},
           "tile": {"tt": 1200, "ff": 800, "ss": 4800}}


def buffered_spine(depth, prefix, *, root="clk", direct=False, **kwargs):
    """Delay each pulse chain at its root until the launch flops have switched."""
    if direct:
        return "\n".join([
            f"X{prefix}delay {root} 0 0 vdd vdd {prefix}src clkdlybuf4s25_1",
            f"C{prefix}src {prefix}src 0 1f",
            f".save v({prefix}src)",
            tapered(depth, root=prefix+"src", prefix=prefix, **kwargs)])
    return "\n".join([
        f"X{prefix}delay {root} 0 0 vdd vdd {prefix}tap clkdlybuf4s25_1",
        f"C{prefix}tap {prefix}tap 0 1f",
        f"X{prefix}driver {prefix}tap 0 0 vdd vdd {prefix}src clkbuf_4",
        f"C{prefix}src {prefix}src 0 1f",
        f".save v({prefix}src)",
        spine(depth, root=prefix+"src", prefix=prefix, **kwargs)])


def clock_tree(name, split=False):
    if name == "tile":
        tree = json.loads((HERE / "clock.json").read_text())
        if split:
            # Give the four launch domains a one-buffer path. Each sum keeps
            # a two-buffer capture path. Keep the borrowed RC and dummy loads.
            launch = tree["drivers"]
            capture = [k for k in tree["leaves"] if k not in launch]
            tree["launch"] = [k for k in launch for _ in range(16)]
            tree["capture"] = [k for k in capture for _ in range(10)]
            cells = tree["cells_and_wires"]
            for i, line in enumerate(cells):
                if line.startswith("Xclkbuf_") and line.split()[-2] in launch:
                    cells[i] = line.replace(" clknet_0_clk ", " clk ")
            cells.append("Claunch_root clk 0 0.0357554p")
        return tree
    if split:
        raise ValueError("the split tree requires a tile")
    nin, nout = graph.WIDTHS[name]
    return dict(cells_and_wires=[], launch=["clk"]*nin, capture=["clk"]*nout,
                drivers=["clk"], leaves=["clk"])


def boundary(tree, inputs):
    """Feed each TX from its launch register and load each SR latch with a DFF."""
    lines = ['.include "hd.spice"', ".save v(clear)", *tree["cells_and_wires"]]
    for node in tree["leaves"]:
        if node != "clk":
            lines.append(f".save v({node})")
    for i, (clk, drive) in enumerate(zip(tree["launch"], inputs, strict=True)):
        lines.extend([drive.replace(f" d{i} 0 ", f" ext{i} 0 "),
                      f"Xlaunch{i} {clk} ext{i} 0 0 vdd vdd d{i} dfxtp_1",
                      f"Claunch{i} d{i} 0 1f", f".save v(ext{i}) v(d{i})"])
    for i, clk in enumerate(tree["capture"]):
        lines.extend([f"Xcapture{i} {clk} q{i} 0 0 vdd vdd out{i} dfxtp_1",
                      f"Cout{i} out{i} 0 6f", f".save v(out{i})"])
    return "\n".join(lines)


def design(name, corner="tt", period=None, *, step=None, words=None, wn=.95, direct=False,
           split=False):
    if period is None:
        period = PERIODS["add2" if name == "add2" else "tile"][corner]
    if period <= 60 or period % 2 or (step is not None and step <= 0):
        raise ValueError("specify an even period above 60 ps and a positive timestep")
    words = WORDS[name] if words is None else words
    nin, nout = graph.WIDTHS[name]
    if not words or any(w < 0 or w >= 1 << nin for w in words):
        raise ValueError("expected input words in the packed operand range")
    launches = [*words, words[-1], words[-1]]
    times = [period*(1+i) for i in range(len(launches))]
    tree = clock_tree(name, split)

    def tapped(depth, prefix, **kwargs):
        k = int(prefix[1:-1])
        return buffered_spine(depth, prefix, root=tree["drivers"][k], direct=direct, **kwargs)

    d = run.design(name, step, period, corner=corner, words=launches, rise=times[0],
                   stop=times[-1] + 3*period, spine_builder=tapped,
                   by_output=name == "tile", wn=wn, energy=True)
    ext = run.stimuli(range(nin), launches, times, period, d["supply_v"])
    sources = "\n".join(ext[2:])
    if d["deck"].count(sources) != 1:
        raise ValueError("unexpected primary input stimulus")
    inputs = ext[2:]
    if name != "tile":
        # The shared stimulus generator places D a fifth-period before its argument.
        falling = [t - period//2 + period//5 for t in times]
        inputs = run.stimuli(range(nin), launches, falling, period, d["supply_v"])[2:]
    d["deck"] = d["deck"].replace(sources, boundary(tree, inputs))
    d["tapered"] = direct
    d["clock"] = tree
    d["static"] = ["clear", *(f"ext{i}" for i in range(nin)), *(f"d{i}" for i in range(nin)),
                   *(f"out{i}" for i in range(nout))]
    if sum(line.startswith("Vd") and " ext" in line for line in d["deck"].splitlines()) != nin:
        raise ValueError("missing launch D sources")
    d["useful"] = len(words)
    return d


def simulate(d, dest):
    run.stage_deck(d, dest)
    ports = hd.stage(dest, d["corner"])
    if (ports["dfxtp_1"] != "CLK D VGND VNB VPB VPWR Q".split() or
            any(ports[k] != "A VGND VNB VPB VPWR X".split()
                for k in ("clkdlybuf4s25_1", "clkbuf_4"))):
        raise ValueError("unexpected HD cell pin order")
    run.simulate(dest)


def main():
    from surfing.sync.check import measure
    from tempfile import TemporaryDirectory

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=WORDS)
    parser.add_argument("--corner", choices=run.CORNERS, default="tt")
    parser.add_argument("--period", type=int, help="root period in ps")
    parser.add_argument("--step", type=int, help="maximum timestep in ps")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--direct", action="store_true", help="omit the final buffer and taper the spine")
    parser.add_argument("--split", action="store_true", help="use one launch and two capture buffer stages")
    parser.add_argument("--reuse", action="store_true", help="analyze an existing trace")
    args = parser.parse_args()
    d = design(args.name, args.corner, args.period, step=args.step, direct=args.direct,
               split=args.split)
    suffix = ("_split" if args.split else "") + ("_direct" if args.direct else "")
    dest = args.out or BUILD / f"{args.name}_{args.corner}{suffix}"
    if args.reuse:
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            run.stage_deck(d, work)
            hd.stage(work, d["corner"])
            for path in work.iterdir():
                if hd.digest(path) != hd.digest(dest / path.name):
                    raise ValueError(f"changed input {path.name}")
    else:
        dest.mkdir(parents=True, exist_ok=False)
        print(f"Running {dest}", flush=True)
        simulate(d, dest)
    report = measure(d, dest)
    result = dest / "results.json"
    result.write_text(json.dumps(report, indent=2, allow_nan=False)+"\n")
    print(f"PASS {report['useful']} words at n+2. {report['worst_slack_ps']} ps. {result}")


if __name__ == "__main__":
    main()
