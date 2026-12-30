"""Drive pulsed SKY130 cells from real gates and time their loaded outputs."""

from argparse import ArgumentParser
from collections import defaultdict
from itertools import product
from pathlib import Path
import json
import os
import subprocess
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
sys.path.insert(0, str(SURF))
from cells.characterize import ARITY, CORNERS, output, source
from tile.shared import stage
from tile.trace import edges, read_raw
import sweep

BUILD = sweep.BUILD / "fitted"


def simulate(corner, key, lines, names, stop):
    dest = BUILD / corner
    c = CORNERS[corner]
    body = [key, ".option scale=1u klu", f".temp {c.temp}",
            ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
            '.include "models.spice"', '.include "and.spice"',
            '.include "../../../../surfing/cells/dual.spice"',
            '.include "../../../../surfing/pulses/chain.spice"',
            f"Vdd vdd 0 {c.volts}", *lines]
    for j in range(0, len(names), 24):
        body.append(".save " + " ".join(f"v({pin})" for pin in names[j:j+24]))
    body += [".control", "set num_threads=1", f"tran {c.step}p {stop}p 0 {c.step}p",
             f"write {key}.raw all", "quit", ".endc", ".end", ""]
    (dest / f"{key}.sp").write_text("\n".join(body))
    raw = dest / f"{key}.raw"
    log = dest / f"{key}.log"
    raw.unlink(missing_ok=True)
    subprocess.run(["ngspice", "-b", "-n", f"{key}.sp", "-o", log.name], cwd=dest,
                   check=True, stdout=subprocess.DEVNULL, env={**os.environ, "OPENBLAS_NUM_THREADS":"1"})
    if any(s in log.read_text().lower() for s in ("error", "warning", "aborted")):
        raise RuntimeError(f"check {log}")
    time, samples = read_raw(raw, stop)
    raw.unlink()
    return time, samples


def cases(op):
    """Offsets in TT ps. Each nominal shift advances one pin before its driver."""
    for bits in map("".join, product("01", repeat=ARITY[op])):
        for phase in (None, -170, -115, -80, -60, -45, -30, -15, 0, 25, 65,
                      120, 160, 185, 205, 225, 245, 275, 370):
            yield bits, phase, -1, 0
        if op == "sbuf":
            continue
        for pin, bit in enumerate(bits):
            if op == "smaj" and int(bit) != output(op, bits):
                continue
            for shift in (20, 50, 100):
                yield bits, -25, pin, shift


def load_gate(name, arg, tap):
    return [f"X{name} {arg}t {arg}f {tap} {name}t {name}f vdd sbuf",
            f"C{name}t {name}t 0 6f", f"C{name}f {name}f 0 6f"]


def bench(op, fo, corner):
    c = CORNERS[corner]
    def scale(v):
        return round(v*c.width/180)

    args = "abc"[:ARITY[op]]
    events = defaultdict(list)
    trials = list(cases(op))
    slot = 6*c.width
    for j, (bits, phase, earlier, shift) in enumerate(trials):
        t = j*slot + 2*c.width
        for i, bit in enumerate(bits):
            rail = "t" if int(bit) else "f"
            arrival = t - (scale(shift) if earlier == i else 0)
            events["d"+args[i]+rail].append((arrival, c.width))
        if phase is not None:
            events["driver"].append((t+scale(20), c.fast))
            tap = t+scale(70-phase)
            events["assist"].append((tap, c.fast))
            events["sink"].append((tap+scale(80), c.fast))
    pins = [arg+s for arg in args for s in "tf"]
    lines = [source(pin, events[pin], c) for pin in ["driver", "assist", "sink", *["d"+p for p in pins]]]
    for arg in args:
        lines.append(f"X{arg} d{arg}t d{arg}f driver {arg}t {arg}f vdd sbuf")
        for r in "tf":
            lines.append(f"C{arg}{r} {arg}{r} 0 1f")
        # Model a shared input to the carry gate. Its driver must also
        # charge the second consumer while it drives the gate under test.
        if op in ("sand", "smaj"):
            lines.extend(load_gate("dummy"+arg, arg, "assist"))
    lines += [f"Xdut {' '.join(pins)} assist yt yf vdd {op}", "Cyt yt 0 1f", "Cyf yf 0 1f"]
    for j in range(fo):
        lines.extend(load_gate(f"r{j}", "y", "sink"))
    name = f"{op}_{fo}"
    result = BUILD / corner / f"{name}.json"
    result.unlink(missing_ok=True)
    time, samples = simulate(corner, name, lines, [*pins, "yt", "yf", "assist"], len(trials)*slot+1)
    pulses = defaultdict(list)
    for pin, volt in samples.items():
        v = edges(time, volt, c.volts/2)
        for rise, fall, peak in zip(v["rise_ps"], v["fall_ps"], v["peak_v"], strict=True):
            pulses[int(rise//slot), pin].append((rise, fall-rise, peak/c.volts))
    rows = []
    for j, (bits, phase, earlier, shift) in enumerate(trials):
        active = [arg+("t" if int(bit) else "f") for arg, bit in zip(args, bits)]
        if (any(len(pulses[j, pin]) != int(pin in active) for pin in pins)
                or len(pulses[j, "assist"]) != int(phase is not None)):
            raise ValueError(f"unexpected input pulse on {corner} {op} FO{fo}, trial {j}")
        inputs = [pulses[j, pin][0] for pin in active]
        y, quiet = ("yt", "yf") if output(op, bits) else ("yf", "yt")
        valid = len(pulses[j, y]) == 1 and pulses[j, y][0][2] >= .9 and not pulses[j, quiet]
        if not valid and earlier == -1:
            raise ValueError(f"{corner} {op} {fo} {j} {trials[j]} {pulses[j,y]} {pulses[j,quiet]}")
        enables = [i for i, val in enumerate(bits) if op != "smaj" or int(val) == output(op, bits)]
        pair = sorted(enables, key=lambda i: inputs[i][0])[:2]
        last = inputs[pair[-1]][0]
        row = dict(op=op, pattern=bits, fanout=fo, early=earlier, shift=shift, valid=valid,
                   phase=None if phase is None else last-pulses[j, "assist"][0][0],
                   skew=last-inputs[pair[0]][0], input_width=inputs[pair[-1]][1])
        if valid:
            row.update(delay=pulses[j, y][0][0]-last, width=pulses[j,y][0][1])
        rows.append(row)
    result.write_text(json.dumps(rows, indent=2, allow_nan=False)+"\n")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("corner", choices=CORNERS)
    parser.add_argument("op", nargs="*", help="optional subset of sbuf, sand, sxor and smaj")
    options = parser.parse_args()
    sweep.fetch_models()
    corner = options.corner
    stage(BUILD/corner, corner)
    for op in options.op or ARITY:
        if op not in ARITY:
            parser.error(f"unknown cell {op}")
        for fo in (1,2):
            print(corner, op, fo, flush=True)
            bench(op, fo, corner)
