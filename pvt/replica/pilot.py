"""Check loaded, gated clocks from the fixed ring with extracted cell capacitances."""

import argparse
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUILD = ROOT / "build/pvt/replica"
sys.path[:0] = [str(ROOT / "clock/oscillator"), str(ROOT)]
from clock.oscillator import measure as crossings
import source
from surfing.reference import hd
from surfing.tile import run, trace
from ring import PATHS
from budget import load


def fixed(style, caps=None):
    """Keep the source's stop latch and gated output. Replace the selectable path."""
    old = source.source()

    def index(inst):
        return next(i for i, row in enumerate(old) if row.startswith("X" + inst + " "))

    rows = old[index("ens"):index("delay1")]
    prev = "ring"
    path = PATHS[style]
    for i, pin in enumerate(path, 1):
        kind, input_pin = pin.split(".")
        inputs = prev
        if kind == "and2_1":
            inputs = f"{prev} vdd" if input_pin == "A" else f"vdd {prev}"
        out = f"n{i}" if i < len(path) else "feedback"
        rows.extend([f"Xstage{i} {inputs} 0 0 vdd vdd {out} {kind}", f"C{out} {out} 0 1f"])
        prev = out
    rows += old[index("raw"):]
    if caps is None:
        return rows
    # The external bridge and tile loads start at the two output ports.
    # Add the source's own routes to those ports, including local fanout.
    devices = [line for line in rows if line.startswith("X")]
    nets = [line.split()[-2] for line in devices]
    return devices + [f"C{n} {n} 0 {caps[n]:.12g}f" for n in nets]


def cards(folder, process, style):
    pins = hd.stage(folder, process)
    path = folder / "hd.spice"
    source.extracted(path, pins)
    kind = "clkdlybuf4s25_1"
    pattern = rf"^\.subckt {kind} .*?^\.ends$"
    block, = re.findall(pattern, (HERE.parent / "cellrc/clock.spice").read_text(), re.M | re.S)
    if block.splitlines()[0].split()[2:] != pins[kind]:
        raise ValueError(f"GDS and schematic pins differ for {kind}")
    text, count = re.subn(pattern, block, path.read_text(), flags=re.M | re.S)
    if count != 1:
        raise ValueError(f"missing {kind} schematic")
    path.write_text(text)
    for row in fixed(style) + source.load():
        if row.startswith("X") and len(row.split()) - 2 != len(pins[row.split()[-1]]):
            raise ValueError(row)


def deck(spec, period, step, style, caps=None):
    vdd = spec["voltage_v"]
    start = 10000
    first = start + round(4.3 * period)
    last = first + 6 * period
    stop = last + 4 * period + 3

    def pulse(signal, on, off):
        return f"V{signal} {signal} 0 PWL(0 0 {on-25}p 0 {on+25}p {vdd} {off-25}p {vdd} {off+25}p 0)"

    lines = ["Fixed SKY130 HD ring", ".option scale=1u klu", f'.temp {spec["temperature_c"]}',
             ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
             ".include models.spice", ".include hd.spice", f"Vdd vdd 0 {vdd}",
             *fixed(style, caps), *source.load(), pulse("enable", start, last + 2 * period), pulse("gate", first, last),
             ".save v(enable) v(gate) v(raw) v(gated) v(ring) v(feedback)",
             ".control", "set num_threads=1", f"tran {step}p {stop}p 0 {step}p",
             "write trace.raw all", "rusage all", "quit", ".endc", ".end", ""]
    return "\n".join(lines), stop


def parameters(name):
    manifest, tile = load()
    return manifest[name], tile[name]["period_ps"]


def simulate(name, dest, step, style, caps):
    spec, period = parameters(name)
    step = step or max(5, period // 220)
    dest.mkdir(parents=True, exist_ok=False)
    cards(dest, spec["process"], style)
    netlist, _ = deck(spec, period, step, style, caps)
    (dest / "run.sp").write_text(netlist)
    run.simulate(dest)
    result = measure(name, dest, style, step, caps)
    (dest / "measured.json").write_text(json.dumps(result, indent=2) + "\n")
    pairs = result["gated_fs"]
    print(name, "periods in ps", [(y[0]-x[0])/1000 for x, y in zip(pairs, pairs[1:])],
          "max slew in fs", result["slew_fs"], flush=True)


def measure(name, dest, style, step, caps):
    spec, period = parameters(name)
    expected, stop = deck(spec, period, step, style, caps)
    if (dest / "run.sp").read_text() != expected:
        raise ValueError(f"{dest}: stale circuit or stimulus")
    t, traces = trace.read_raw(dest / "trace.raw", stop)
    vdd = spec["voltage_v"]
    for node in ("gate", "enable", "gated"):
        crossings.pulses(t, traces[node], vdd)
    # Keep a raw-clock failure visible even when the closed gate filtered it.
    thresholds = {str(i): crossings.crossing_times(t, traces["raw"], vdd, i/100)
                  for i in (10, 20, 50, 80, 90)}
    raw_counts = {k: len(v) for k, v in thresholds.items()}
    enable_end = crossings.crossing_times(t, traces["enable"], vdd, 0.5)[0][1]
    park_peak = max(v for s, v in zip(t, traces["raw"]) if 1000*s > enable_end)
    raw = dict(pulses=raw_counts, full_swing=len(set(raw_counts.values())) == 1,
               max_after_disable_v=round(park_peak, 6))
    if raw["full_swing"]:
        crossings.pulses(t, traces["raw"], vdd)
    pairs, slew = crossings.pulses(t, traces["gated"], vdd, 0.2)
    if len(pairs) < 4:
        raise ValueError("too few complete pulses")
    return dict(corner=name, style=style, step_ps=step, gated_fs=pairs, slew_fs=slew, raw=raw,
                hashes={n: hd.digest(dest / n) for n in ("run.sp", "hd.spice", "models.spice")},
                payload=trace.payload_sha256(dest / "trace.raw"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("corners", nargs="+", choices=list(load()[0]))
    parser.add_argument("--route", type=Path, help="routed layout directory")
    parser.add_argument("--style", choices=tuple(PATHS), default="fixed")
    parser.add_argument("--step", type=int)
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_-]*", args.name) or (args.step is not None and args.step <= 0):
        parser.error("expected a new run name and positive time step")
    caps = None
    if args.route:
        from layout import inspect
        caps = inspect(args.route, args.style)["caps_ff"]
    for corner in args.corners:
        simulate(corner, BUILD / args.name / corner, args.step, args.style, caps)
