"""Compare delay and pulse recovery with one or two connected dual-rail sinks."""

from argparse import ArgumentParser
from bisect import bisect_left
from collections import defaultdict
from itertools import product
import json
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parents[1]
sys.path.insert(0, str(SURF))
from cells.characterize import CORNERS, ARITY, output, source
from tile.shared import stage
from tile.trace import read_raw, edges
import sweep

BUILD = sweep.BUILD / "sizing"
HOPS = {"tt": 85, "ff": 55, "ss": 250}
BASE = HERE.parent / "dual.spice"
SIZED = HERE / "sized.spice"


def library(sized):
    return (SIZED if sized else BASE).read_text()


def cell(sized, name, op, inputs, fast, out, fo=1):
    pins = " ".join(a+r for a in inputs for r in "tf")
    size = f" fo={fo}" if sized else ""
    return f"X{name} {pins} {fast} {out}t {out}f vdd {op}{size}"


def caps(name, ff):
    return [f"C{name}{r} {name}{r} 0 {ff}f" for r in "tf"]


def transient(corner, sized, key, body, signals, stop, *, dest=None, devices=None, step=None):
    dest = BUILD / corner if dest is None else dest
    c = CORNERS[corner]
    devices = library(sized) if devices is None else devices
    step = c.step if step is None else step
    title = ("sized" if sized else "base") + "_" + key
    lines = [title, ".option scale=1u klu", f".temp {c.temp}",
             ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
             '.include "models.spice"', '.include "and.spice"', devices,
             f"Vdd vdd 0 {c.volts}", *body]
    for j in range(0, len(signals), 24):
        lines.append(".save " + " ".join(f"v({pin})" for pin in signals[j:j+24]))
    lines += [".control", "set num_threads=1", f"tran {step}p {stop}p 0 {step}p",
              f"write {title}.raw all", "quit", ".endc", ".end", ""]
    deck = dest / f"{title}.sp"
    deck.write_text("\n".join(lines))
    raw = dest / f"{title}.raw"
    log = dest / f"{title}.log"
    raw.unlink(missing_ok=True)
    subprocess.run(["ngspice", "-n", "-b", deck.name, "-o", log.name], cwd=dest,
                   check=True, stdout=subprocess.DEVNULL,
                   env={**os.environ, "OPENBLAS_NUM_THREADS": "1"})
    if any(s in log.read_text().lower() for s in ("warning", "error", "aborted")):
        raise RuntimeError(f"check {log}")
    data = read_raw(raw, stop)
    raw.unlink()
    return data


def pulse(t, v, pin, bit, supply, runts):
    """Record weak pulses without losing the timings of later trials."""
    active, quiet = (pin+"t", pin+"f") if bit else (pin+"f", pin+"t")
    e = edges(t, v[active], supply/2)
    if (len(e["rise_ps"]) != 1 or len(e["fall_ps"]) != 1 or e["rise_ps"][0] >= e["fall_ps"][0]
            or max(v[quiet]) >= .5*supply):
        raise ValueError(f"bad {active} event at {t[0]} ps: {e}, quiet max {max(v[quiet])}")
    if e["peak_v"][0] < .9*supply:
        runts[active] = e["peak_v"][0]
    return e["rise_ps"][0], e["fall_ps"][0]-e["rise_ps"][0], max(v[quiet])/supply


def characterize(corner, sized, op, fo, live, **simulation):
    """Time every pattern with the central assist low, then pulsed.

    Keep the driver and sink pulses in both cases. Only the gate under
    test switches between assisted and unassisted operation.
    """
    c, hop = CORNERS[corner], HOPS[corner]
    args = "abc"[:ARITY[op]]
    prefix = "d" if live else ""
    patterns = list(map("".join, product("01", repeat=len(args))))
    trials = [(patterns[0], "prime")]
    trials += list(product(patterns, ["off", "on"]))
    slot = 6*c.width
    events = defaultdict(list)
    for j, (pattern, mode) in enumerate(trials):
        t = slot*j + c.width
        for pin, bit in zip(args, pattern, strict=True):
            rail = "t" if bit == "1" else "f"
            events[prefix+pin+rail].append((t, c.width))
        if live:
            events["driver"].append((t+round(hop/4), c.fast))
            t += hop
        if mode != "off":
            events["assist"].append((t-round(c.fast/4), c.fast))
        events["sink"].append((t+hop, c.fast))
    pins = [a+r for a in args for r in "tf"]
    drives = (["driver"] if live else []) + ["assist", "sink"] + [prefix+p for p in pins]
    lines = [source(name, events[name], c) for name in drives]
    if live:
        for pin in args:
            lines += [cell(sized, "drv"+pin, "sbuf", ["d"+pin], "driver", pin), *caps(pin, 1)]
    lines += [cell(sized, "dut", op, args, "assist", "y", fo), *caps("y", 1)]
    sinks = [f"r{i}" for i in range(fo)]
    for name in sinks:
        lines += [cell(sized, name, "sbuf", ["y"], "sink", name), *caps(name, 6)]
    reset = ["xdut.gt", "xdut.gf", "xdut.xt.pre", "xdut.xf.pre"]
    outputs = ["y", *sinks]
    rails = [p+r for p in outputs for r in "tf"]
    key = f"{'live' if live else 'ideal'}_{op}_{fo}"
    time, volts = transient(corner, sized, key, lines, pins+rails+reset,
                            slot*len(trials)+1, **simulation)
    results = []
    for j, (pattern, mode) in enumerate(trials):
        start = bisect_left(time, slot*j)
        stop = bisect_left(time, slot*(j+1)) if j+1 < len(trials) else len(time)
        t = time[start:stop]
        v = {pin: values[start:stop] for pin, values in volts.items()}
        result = output(op, pattern)
        runts = {}
        arrivals = [pulse(t, v, pin, bit == "1", c.volts, runts)[0]
                    for pin, bit in zip(args, pattern, strict=True)]
        enabled = max(arrivals)
        if op == "smaj":
            # In a unanimous word the first agreeing pair can discharge g.
            enables = [a for a, b in zip(arrivals, pattern, strict=True) if int(b) == result]
            enabled = sorted(enables)[1]
        y, width, quiet = pulse(t, v, "y", result, c.volts, runts)
        for sink in sinks:
            if pulse(t, v, sink, result, c.volts, runts)[0] <= y:
                raise ValueError(f"premature sink at {t[0]}")
        last = max(i for i in range(len(t)) if max(v[p][i] for p in rails) > .1*c.volts
                   or min(v[p][i] for p in reset) < .9*c.volts)
        if y <= enabled or last+1 >= len(t):
            raise ValueError(f"bad delay or reset at {t[0]}")
        if mode == "prime" and runts:
            raise ValueError(f"runt on conditioning pulse: {runts}")
        if mode != "prime":
            results.append(dict(op=op, fo=fo, pattern=pattern, mode=mode,
                                delay_ps=round(y-enabled, 3), width_ps=round(width, 3),
                                quiet_peak=round(quiet, 4), reset_ps=round(t[last+1]-enabled, 3)))
            if runts:
                results[-1]["runt_v"] = runts
    return results


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--corner", choices=CORNERS, action="append")
    parser.add_argument("--op", choices=ARITY, action="append")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--base", action="store_true")
    args = parser.parse_args()
    sweep.fetch_models()
    for corner in args.corner or CORNERS:
        dest = BUILD / corner
        stage(dest, corner)
        for op in args.op or ARITY:
            for fo in (1, 2):
                rows = characterize(corner, not args.base, op, fo, args.live)
                slow = max(r["delay_ps"] for r in rows if r["mode"] == "on")
                fast = min(r["delay_ps"] for r in rows if r["mode"] == "off")
                failures = [r for r in rows if "runt_v" in r]
                print(f"{corner} {op} FO{fo} on ≤ {slow} ps, off ≥ {fast} ps, "
                      f"{len(failures)} weak pulses", flush=True)
                for row in failures:
                    print("REJECT", row, flush=True)
                key = f"{'base' if args.base else 'sized'}_{'live' if args.live else 'ideal'}_{op}_{fo}"
                (dest / f"{key}.json").write_text(json.dumps(rows, indent=2, allow_nan=False)+"\n")


if __name__ == "__main__":
    main()
