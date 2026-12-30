"""Simulate two reset options on the same cut of the fanout tile."""

from argparse import ArgumentParser
import json
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parents[1]
sys.path.insert(0, str(SURF))
from cells.characterize import CORNERS
from layout.deck import shared
from tile.shared import stage
import sweep

BUILD = sweep.BUILD / "width"
OUTPUTS = (1740, 1751, 1752)
WIDEN = (1603, 1604, 1648, 1651, 1652, 1697, 1740, 1751, 1752)
SELECTED = tuple(sorted((*WIDEN, 1699)))
MODES = {"base": (), "wide": WIDEN, "selected": SELECTED, "skew_base": (),
         "skew_selected": SELECTED, "extracted_base": (), "extracted_selected": SELECTED,
         "single": (1604,), "extracted_single": (1604,),
         "extracted_sense2": (), "extracted_selected_sense2": SELECTED,
         "extracted_single_sense2": (1604,)}
# Delay both inputs of AND 1602 on three otherwise identical launches.
SKEW_PS = {"tt": {1: 19, 3: 45, 6: 95},
           "ff": {1: 9, 3: 25, 6: 55},
           "ss": {1: 88, 3: 180, 6: 265}}
CASES = {c: ("base", "wide", "selected", "skew_base", "skew_selected") for c in CORNERS}
CASES.update({k: ("base", "selected", "extracted_base", "extracted_selected",
                  "extracted_sense2", "extracted_selected_sense2")
              for k in ("strong", "seven", "nominal")})
CASES["strong"] += ("single", "extracted_single", "extracted_single_sense2")


def devices():
    """Keep the y-to-r2 stage intact so the output drives the same gate widths."""
    return (HERE.parent / "dual.spice").read_text() + "\n\n" + (HERE / "width.spice").read_text()


def pwl(name, pulses, supply):
    if not pulses:
        return f"V{name} {name} 0 0"
    rows = [f"V{name} {name} 0 PWL(0 0"]
    last = 0
    for rise, width, slew in pulses:
        t0 = rise-slew/2
        if t0 <= last or width <= slew:
            raise ValueError(f"overlapping ramps on {name}")
        last = t0+width+slew
        rows.append(f"+ {t0:.4f}p 0 {t0+slew:.4f}p {supply} "
                    f"{t0+width:.4f}p {supply} {last:.4f}p 0")
    return "\n".join(rows) + ")"


def pins(i):
    return [f"t{i}", f"n{i}"]


def internal(i, mode):
    names = ("gt", "gf", "xt.r2", "xt.r3", "xt.pre", "xf.r2", "xf.r3", "xf.pre")
    if mode.startswith("extracted_"):
        names = [name.replace(".", "_") for name in names]
    return [f"xg{i}.{name}" for name in names]


def netlist(case, mode, data):
    corner = data["corner"]
    c = CORNERS[corner]
    frames = data["records"]
    period = data["period_ps"]
    roots = [300+j*period for j in range(len(frames))]
    stop = roots[-1] + 5*period//2 + 1
    if mode.startswith("extracted_"):
        cells = shared("\n".join((SURF/name).read_text() for name in (
            "layout/rails.spice", "drive/wsbuf.spice", "drive/wsxor.spice")))
        receiver = shared((SURF/"layout/support.spice").read_text())
    else:
        cells = devices()
        receiver = (SURF/"io/io.spice").read_text()
    rx = "surf_rx"
    if mode.endswith("sense2"):
        rx = "surf_rx_sense2"
        receiver += "\n" + shared((SURF/"layout/sense2.spice").read_text())
    lines = [f"Reset width {case} {mode}", ".option scale=1u klu", f".temp {c.temp}",
             ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
             '.include "models.spice"', '.include "and.spice"', cells, receiver,
             f"Vdd vdd 0 {c.volts}",
             f"Vclear clear 0 PWL(0 {c.volts} 100p {c.volts} 130p 0)"]
    save = []
    for i in data["pins"]:
        for bit, pin in zip((1, 0), pins(i)):
            seq = []
            for j, (root, frame) in enumerate(zip(roots, frames, strict=True)):
                value, rise, width = frame["events"][str(i)]
                if value == bit:
                    if mode.startswith("skew_") and i in (1550, 1552):
                        rise += SKEW_PS[corner].get(j, 0)
                    seq.append((root+rise, width, c.slew))
            lines.append(pwl(pin, seq, c.volts))
            save.append(pin)
    for level in range(10, 15):
        seq = []
        for root, frame in zip(roots, frames, strict=True):
            rise, width, slew = frame["taps"][str(level)]
            seq.append((root+rise, width, slew/.6))
        lines.append(pwl(f"f{level}", seq, c.volts))
        save.append(f"f{level}")
    for node in data["cells"]:
        i, level, op = node["id"], node["level"], node["op"]
        if i in MODES[mode]:
            op = "w"+op
        args = [p for a in node["args"] for p in pins(a)]
        lines.append(" ".join([f"Xg{i}", *args, f"f{level}", *pins(i), "vdd", op]))
        for p in pins(i):
            lines.append(f"C{p} {p} 0 {3 if i in OUTPUTS else 1}f")
        save += pins(i)+internal(i, mode)
    for i in OUTPUTS:
        lines += [f"Xrx{i} t{i} n{i} clear q{i} vdd {rx}", f"Cq{i} q{i} 0 6f"]
        save.append(f"q{i}")
    for j in range(0, len(save), 24):
        lines.append(".save " + " ".join(f"v({p})" for p in save[j:j+24]))
    if mode.startswith("skew_") or case not in CORNERS:
        lines.append(".save i(vdd)")
    lines += [".control", "set num_threads=1", f"tran {c.step}p {stop}p 0 {c.step}p",
              "write trace.raw all", "quit", ".endc", ".end", ""]
    return "\n".join(lines), stop


def simulate(case, mode, data):
    dest = BUILD / case / mode
    stage(dest, data["corner"])
    deck, _ = netlist(case, mode, data)
    (dest/"run.sp").write_text(deck)
    (dest/"trace.raw").unlink(missing_ok=True)
    subprocess.run(["ngspice", "-n", "-b", "run.sp", "-o", "run.log"], cwd=dest,
                   check=True, stdout=subprocess.DEVNULL,
                   env={**os.environ, "OPENBLAS_NUM_THREADS": "1"})
    log = (dest/"run.log").read_text().lower()
    if any(s in log for s in ("warning", "error", "aborted")) or not (dest/"trace.raw").exists():
        raise RuntimeError(f"check {dest/'run.log'}")
    print(case, mode, flush=True)


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--case", choices=CASES, action="append")
    p.add_argument("--mode", choices=MODES, action="append")
    args = p.parse_args()
    data = json.loads((BUILD/"fixture.json").read_text())
    sweep.fetch_models()
    for case in args.case or CASES:
        for mode in args.mode or CASES[case]:
            if mode not in CASES[case]:
                p.error(f"{mode} is unavailable for {case}")
            simulate(case, mode, data[case])


if __name__ == "__main__":
    main()
