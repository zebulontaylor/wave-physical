"""Generate and measure an entire connected dual-rail SKY130 datapath."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
ARRAY = SURF.parents[1] / "wave-array/surfing"
sys.path[:0] = [str(SURF.parent), str(ARRAY)]

import graph
from levels import levels as grouped_levels
from patterns import analog
from surfing import sweep
from surfing.pulses.chain import spine
from surfing.pulses.sizing import tapered
from surfing.tile.shared import stage
from surfing.tile.measure import Reject, measure
from surfing.tile.shifts import perturb
from surfing.tree.tree import distribute

# Supply in V, temperature in °C, period and maximum timestep in ps.
CORNERS = {"tt": (1.8, 25, 1000, 5), "ff": (1.95, -40, 700, 3),
           "ss": (1.4, -40, 3000, 14)}
GROUPED_PS = {"tt": 900, "ff": 600, "ss": 2700}
WORDS = {
    "dot4": [0, 0xffffffff, 0x3f471cde, 0x4683f17b],
    "tile": [0, 0xffffffffffffffff, 0x3f4746831cdef17b,
             0xc0b8b97ce3210e84, 0xff0000fffe120fab, 0xc75f6174b9e5808f],
}
LIB = ["cells/dual.spice", "io/io.spice", "pulses/chain.spice"]
BUILD = sweep.BUILD / "tile"


def rail(bit):
    return [f"t{bit}", f"n{bit}"]


def stimuli(inputs, words, times, period, vdd=1.8):
    lines = [sweep.source("clk", "clk 0", times, period/2, [vdd]*len(words)),
             f"Vclear clear 0 PWL(0 {vdd} 100p {vdd} 130p 0)"]
    for bit in inputs:
        value = (words[0] >> bit & 1)*vdd
        values = [f"0 {value}"]
        for t, word in zip(times[1:], words[1:], strict=True):
            new = (word >> bit & 1)*vdd
            if new != value:
                values.append(f"{t-period//5-15}p {value} {t-period//5+15}p {new}")
                value = new
        params = f"PWL({' '.join(values)})" if len(values) > 1 else str(value)
        lines.append(f"Vd{bit} d{bit} 0 {params}")
    return lines


def design(name, step=None, period=None, *, corner="tt", assist=True, balance=0,
           words=None, rise=200, stop=None, spine_builder=spine, by_output=False,
           wn=.8, energy=False, graph_obj=None, sized=False):
    vdd, temp, preset, timestep = CORNERS[corner]
    period = preset if period is None else period
    step = timestep if step is None else step
    g = graph.build(name) if graph_obj is None else graph_obj
    # Multi-output transmitters share a pulse and one static input driver.
    bits = g.get("input_bits", g["inputs"])
    groups = [[i for i in g["inputs"] if bits[i] == j] for j in range(graph.WIDTHS[name][0])]
    if any(len(group) not in (1, 2, 4) for group in groups):
        raise ValueError("each input needs one, two or four output pairs")
    first = [group[0] for group in groups]
    libs = LIB + (["io/fanout.spice"] if "input_bits" in g else [])
    if sized:
        libs[0] = "cells/sizing/sized.spice"
    if any(n["op"] == "sxor3" for n in g["nodes"]):
        libs.append("fused/parity.spice")
    words = WORDS[name] if words is None else words
    times = [rise + period*i for i in range(len(words))]
    if stop is None:
        stop = times[-1] + 24*max(period, preset)//10
    source = dict(rise_ps=times[0], period_ps=period, words=words, stop_ps=stop)
    inputs, outputs = g["inputs"], g["outputs"]
    pins = dict(inputs=list(map(rail, inputs)), outputs=list(map(rail, outputs)),
                root="clk", spines=[], q=[f"q{j}" for j in range(len(outputs))])
    levels = grouped_levels(g, by_output=by_output)
    levels[0] = first
    text = [f"Connected SKY130 {name}", ".option scale=1u klu", f".temp {temp}",
            ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
            '.include "models.spice"', '.include "and.spice"',
            *(f'.include "{Path(p).name}"' for p in libs), f"Vdd vdd 0 {vdd}",
            *stimuli(range(len(groups)), words, times, period, vdd)]
    count = 4 if name == "tile" else 1
    for k in range(count):
        prefix = f"b{k}_"
        extra = {"wn":wn} if wn != .8 else {}
        text.append(spine_builder(len(levels), prefix=prefix, short=True, **extra))
        taps = [f"{prefix}{j}" for j in range(len(levels))]
        pins["spines"].append(taps)
        for j, level in enumerate(levels):
            group = level[k*len(level)//count:(k+1)*len(level)//count]
            branches = [f"f{i}" for i in group]
            tree, _ = distribute(taps[j], f"p{k}_{j}_", branches, 64, tx=j == 0)
            text.append(tree)
    pins["taps"] = pins["spines"][0]
    pins["leaves"] = [[f"f{i}" for i in level] for level in levels]
    for j, group in enumerate(groups):
        cell = "surf_tx" + (str(len(group)) if len(group) > 1 else "")
        rails = " ".join(pin for i in group for pin in rail(i))
        text.append(f"Xtx{j} d{j} f{group[0]} {rails} vdd {cell}")
    fanout = Counter(x for n in g["nodes"] for x in n["args"])
    for n in g["nodes"]:
        i = n["id"]
        args = " ".join(pin for x in n["args"] for pin in rail(x))
        fast = f"f{i}" if assist else "0"
        if not assist:
            text.append(f"Cpadf{i} f{i} 0 3f")
        size = " fo=2" if sized and fanout[i] == 2 else ""
        text.append(f"Xg{i} {args} {fast} t{i} n{i} vdd {n['op']}{size}")
    for j, i in enumerate(outputs):
        text.append(f"Xrx{j} t{i} n{i} clear q{j} vdd surf_rx")
        text.append(f"Cq{j} q{j} 0 6f")
    saves = ["clk", *pins["q"], *(t for s in pins["spines"] for t in s)]
    for level in [inputs, *levels[1:]]:
        for i in level:
            for node in rail(i):
                cap = 3 if i in outputs else 1
                text.append(f"Cwire{node} {node} 0 {cap}f")
                if balance and fanout[i] < 2:
                    text.append(f"Cbal{node} {node} 0 {balance}f")
                saves.append(node)
            if i not in inputs or i in first:
                saves.append(f"f{i}")
    for start in range(0, len(saves), 24):
        text.append(".save " + " ".join(f"v({s})" for s in saves[start:start+24]))
    if energy:
        text.append(".save i(vdd)")
    text += [".control", "set num_threads=1", f"tran {step}p {stop}p 0 {step}p",
             "write trace.raw all", "rusage all", "quit", ".endc", ".end", ""]
    return dict(name=name, source=source, pins=pins, deck="\n".join(text), step_ps=step,
                corner=corner, supply_v=vdd, temperature_c=temp, assist=assist,
                balance_ff=balance, by_output=by_output, wn=wn, energy=energy,
                libs=libs, graph=g, groups=groups, sized=sized,
                tapered=spine_builder is tapered)


def variant(name, rev="v1", **kwargs):
    if rev == "v1":
        return design(name, **kwargs)
    if rev == "repair":
        d = design(name, spine_builder=tapered, wn=1.15, **kwargs)
        # Preserve both operands and the local clock of the failing XOR.
        if name == "dot4":
            d["probes"] = ["t464", "n464", "t466", "n466", "f474"]
        return d
    if rev not in ("v1b", "tapered", "sized", "grouped"):
        raise ValueError(rev)
    # Repeat the last word to check recovery without input changes.
    burst = analog(name)
    if rev == "grouped" and kwargs.get("period") is None:
        kwargs["period"] = GROUPED_PS[kwargs.get("corner", "tt")]
    if rev in ("tapered", "sized", "grouped"):
        kwargs.setdefault("spine_builder", tapered)
    width = {"sized": .875, "grouped": 1.15}.get(rev, .95)
    return design(name, words=burst + [burst[-1]], by_output=True,
                  wn=width, sized=rev == "sized",
                  energy=True, **kwargs)


def stage_deck(d, dest):
    sweep.fetch_models()
    stage(dest, d["corner"])
    for p in d["libs"]:
        (dest / Path(p).name).write_bytes((SURF / p).read_bytes())
    (dest / "run.sp").write_text(d["deck"])


def simulate(dest):
    trace = dest / "trace.raw"
    trace.unlink(missing_ok=True)
    log = dest / "run.log"
    with log.open("w") as f:
        subprocess.run(["ngspice", "-b", "-n", "run.sp"], cwd=dest,
                       stdout=f, stderr=subprocess.STDOUT, check=True,
                       env={**os.environ, "OPENBLAS_NUM_THREADS":"1"})
    text = log.read_text().lower()
    if not trace.exists() or any(word in text for word in ("error", "warning", "aborted")):
        raise RuntimeError(f"check {log}")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("name", choices=WORDS)
    p.add_argument("--out", type=Path)
    p.add_argument("--step", type=int)
    p.add_argument("--period", type=int)
    p.add_argument("--corner", choices=CORNERS, default="tt")
    p.add_argument("--balance", type=float, default=0)
    p.add_argument("--no-assist", action="store_true")
    p.add_argument("--variant", choices=("v1", "v1b", "tapered", "sized", "repair", "grouped"), default="v1")
    p.add_argument("--data-mv", type=int, default=0, help="evaluation NMOS threshold offset")
    p.add_argument("--timing-mv", type=int, default=0, help="spine |Vt| offset")
    p.add_argument("--split", action="store_true", help="reverse shifts across level halves")
    p.add_argument("--arith-only", action="store_true", help="leave buffer stacks nominal")
    p.add_argument("--recheck", action="store_true", help="reuse a matching deck and trace")
    args = p.parse_args()
    d = variant(args.name, args.variant, step=args.step, period=args.period,
                corner=args.corner, assist=not args.no_assist, balance=args.balance)
    if args.split and not (args.data_mv or args.timing_mv):
        p.error("--split needs a nonzero shift")
    if args.arith_only and not args.data_mv:
        p.error("--arith-only needs a data threshold shift")
    d = perturb(d, args.data_mv, args.timing_mv, args.split, args.arith_only)
    suffix = "" if args.corner == "tt" else f"_{args.corner}"
    if args.no_assist:
        suffix += "_off"
    if args.balance:
        suffix += f"_pad{args.balance:g}"
    if args.step:
        suffix += f"_step{args.step}"
    if args.period:
        suffix += f"_period{args.period}"
    if "variation" in d:
        suffix += f"_data{args.data_mv}_timing{args.timing_mv}"
        if args.split:
            suffix += "_split"
        if args.arith_only:
            suffix += "_arith"
    dest = args.out or BUILD / (args.name + suffix)
    if args.out is None and args.variant != "v1":
        dest = BUILD / args.variant / (args.name + suffix)
    report, failed = dest / "results.json", dest / "failure.json"
    if not args.recheck:
        stage_deck(d, dest)
        report.unlink(missing_ok=True)
        failed.unlink(missing_ok=True)
        simulate(dest)
    try:
        result = measure(d, dest)
    except Reject as err:
        failed.write_text(json.dumps(err.report, indent=2, allow_nan=False) + "\n")
        raise SystemExit(f"FAIL {args.name}, {err}. {failed}") from err
    report.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(f"PASS {args.name}, {len(result['q'])} stored words. {report}")


if __name__ == "__main__":
    main()
