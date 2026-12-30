"""Measure transition timing and pulse survival at the carry-save fork."""

import argparse
import csv
from dataclasses import dataclass
import fcntl
from pathlib import Path
import subprocess
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUILD = ROOT / "build/csa_cells"
sys.path.insert(0, str(ROOT))
from surfing.compact import launch
from surfing.reference import hd


@dataclass(frozen=True)
class Corner:
    supply: float
    temp: int
    period: int
    # Earliest rise, earliest fall, latest rise, latest fall in ps.
    arrivals: tuple


CORNERS = {
    "tt": Corner(1.8, 25, 3200, (1307.248, 1224.901, 2792.558, 2516.651)),
    "ff": Corner(1.95, -40, 2000, (843.920, 782.425, 1739.038, 1576.821)),
    "ss": Corner(1.4, -40, 13000, (4208.544, 4220.850, 11333.026, 9238.914)),
}
LOAD_FF = 1.87488 + 3.077 + 4.562
SLEW_PS = 100


@dataclass(frozen=True)
class Cell:
    fingers: int = 0
    cap_ff: int = 0
    resistance_k: int = 0
    skew_ps: int = 0


CELLS = {
    "fixed": Cell(),
    "cap20": Cell(cap_ff=20),
    "rc10": Cell(cap_ff=20, resistance_k=10),
    "rc20": Cell(cap_ff=20, resistance_k=20),
    "dlxtn_1": Cell(),
    "boost2c20": Cell(2, 20),
    "boost4c10": Cell(4, 10),
    "boost4c20": Cell(4, 20),
    "boost4c32": Cell(4, 32),
    "boost4c20early": Cell(4, 20, skew_ps=-100),
    "boost4c20late": Cell(4, 20, skew_ps=100),
}


@dataclass(frozen=True)
class Slot:
    kind: str
    arrival: float
    rise: bool
    width: int = 0


def stimulus(corner):
    """Alternate polarities, then alternate the extrema on consecutive clocks."""
    e_rise, e_fall, l_rise, l_fall = corner.arrivals
    enable = corner.period // 2
    phases = set(corner.arrivals)
    phases.update(enable + delta for delta in (-200, -100, 0, 100, 200))
    if corner == CORNERS["tt"]:
        phases.update((2000, 2200, 2400, 2600))
    slots = [Slot("phase", t, rising) for t in sorted(phases) for rising in (True, False)]
    for rise, fall in ((e_rise, l_fall), (l_rise, e_fall), (e_rise, e_fall),
                       (l_rise, l_fall), (e_rise, l_fall)):
        slots.extend((Slot("stream", rise, True), Slot("stream", fall, False)))
    for arrival in (min(e_rise, e_fall), enable - 100, enable + 200):
        for width in (100, 200, 400, 800):
            if arrival + width + 100 >= corner.period:
                continue
            for rising in (True, False):
                slots.append(Slot("pulse", arrival, rising, width))
                # Change the held value to condition the next pulse.
                slots.append(Slot("reset", enable + 100, rising))
    return slots


def source(name, supply, initial, edges):
    """Specify crossing times and 20–80% slews in ps."""
    points = [f"0 {supply * initial}"]
    for time, rise, slew in edges:
        half = slew / 1.2
        points.append(f"{time-half:.6f}p {supply * (not rise)} {time+half:.6f}p {supply * rise}")
    return f"V{name} {name} 0 PWL(" + "\n+ ".join(points) + ")"


def circuit(name, cell):
    lines = [f"V{name} data d{name} 0", f"C{name} y{name} 0 {LOAD_FF}f"]
    if name == "dlxtn_1":
        return lines + [f"X{name} d{name} gate0 0 0 vdd vdd y{name} dlxtn_1"]
    mid = f"m{name}"
    drive = f"r{name}" if cell.resistance_k else mid
    weak = "wn=0.42 wp=0.64" if cell.fingers else ""
    lines.append(f"Xdrive{name} d{name} {drive} vdd invert {weak}")
    lines.append(f"Xout{name} {mid} y{name} vdd invert")
    if cell.resistance_k:
        lines.append(f"R{name} {drive} {mid} {cell.resistance_k}k")
    if cell.cap_ff:
        lines.append(f"Cmid{name} {mid} 0 {cell.cap_ff}f")
    for i in range(cell.fingers):
        lines.append(f"X{name}_{i} d{name} gate{cell.skew_ps} en{cell.skew_ps} {mid} vdd finger")
    return lines


def deck(corner, slots, cells, step):
    period = corner.period
    edges = []
    for index, slot in enumerate(slots, 1):
        time = index * period + slot.arrival
        # A full swing must fit inside a 100 ps glitch.
        slew = 50 if slot.width == 100 else SLEW_PS
        edges.append((time, slot.rise, slew))
        if slot.width:
            edges.append((time + slot.width, not slot.rise, slew))
    lines = ["Carry-save fork", ".option scale=1u", f".temp {corner.temp}",
             ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
             '.include "models.spice"', '.include "and.spice"', '.include "hd.spice"',
             f'.include "{HERE}/assist.spice"', f"Vdd vdd 0 {corner.supply}",
             source("data", corner.supply, False, edges)]
    for skew in sorted({cell.skew_ps for cell in cells.values()}):
        clock = []
        for i in range(1, len(slots) + 1):
            clock.append((i * period, True, SLEW_PS))
            clock.append((i * period + period/2 + skew, False, SLEW_PS))
        lines.append(source(f"gate{skew}", corner.supply, False, clock))
        lines.append(f"Xgate{skew} gate{skew} en{skew} vdd invert")
    for name, cell in cells.items():
        lines.extend(circuit(name, cell))
    vectors = " ".join(f"v(y{name}) i(V{name})" for name in cells)
    stop = (len(slots) + 1) * period
    lines.extend([".control", "set num_threads=1", "set wr_singlescale", "set numdgt=12",
                  f"tran {step}p {stop}p 0 {step}p", f"wrdata trace.dat v(data) {vectors}",
                  "quit", ".endc", ".end"])
    return "\n".join(lines) + "\n"


def check_models():
    """Read only the pinned local primitive and low-transparent latch models."""
    for manifest, cache in ((hd.sweep.HERE / "models.sha256", hd.shared.CACHE),
                            (hd.HERE / "models.sha256", hd.CACHE)):
        for line in manifest.read_text().splitlines():
            checksum, name = line.split()
            if cache == hd.CACHE and not name.startswith(hd.HVT):
                continue
            path = cache / Path(name).name
            if hd.digest(path) != checksum:
                raise ValueError(f"unexpected model at {path}")
    if hd.digest(launch.BUILD / launch.LATCH) != launch.DIGEST:
        raise ValueError("unexpected SKY130 latch model")


def simulate(name, slots, cells, step, dest, reuse):
    corner = CORNERS[name]
    source = deck(corner, slots, cells, step)
    if reuse:
        if (dest / "run.sp").read_text() != source:
            raise ValueError(f"stale transient in {dest}")
    else:
        dest.mkdir(parents=True, exist_ok=True)
        hd.shared.stage(dest, name)
        (dest / "hd.spice").write_text(hd.hvt_models(name) + "\n" + launch.latch())
        (dest / "run.sp").write_text(source)
        with open("/tmp/wavepipe-csa-explore.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            subprocess.run(["ngspice", "-b", "-n", "run.sp", "-o", "run.log"], cwd=dest,
                           check=True, stdout=subprocess.DEVNULL)
    log = (dest / "run.log").read_text().lower()
    if any(word in log for word in ("aborted", "warning", "error")):
        raise RuntimeError(f"check {dest}/run.log")
    trace = np.loadtxt(dest / "trace.dat")
    if not np.isfinite(trace).all() or trace[-1, 0] * 1e12 < (len(slots)+1)*corner.period - 0.01:
        raise ValueError(f"invalid transient in {dest}")
    return trace


def crossings(time, wave, level):
    """Interpolate all crossings, including reversals."""
    left = np.flatnonzero((wave[:-1] < level) != (wave[1:] < level))
    fraction = (level - wave[left]) / (wave[left+1] - wave[left])
    return time[left] + fraction * (time[left+1] - time[left])


def measure(name, slots, cells, trace):
    corner = CORNERS[name]
    period, supply = corner.period, corner.supply
    time = trace[:, 0] * 1e12
    # A valid transition can settle after the next root edge. Check through
    # the quiet part of the next cycle, before its earliest data ramp.
    offset = min(corner.arrivals) / 2
    for index, slot in enumerate(slots, 1):
        origin = period * index
        sample = slice(*np.searchsorted(time, [origin + offset, origin + offset + period]))
        rel = time[sample] - origin
        data = trace[sample, 1] / supply
        inputs = crossings(rel, data, .5)
        expected = 2 if slot.width else 1
        if len(inputs) != expected or abs(inputs[0] - slot.arrival) > .01:
            raise ValueError(f"bad input in {slot}")
        for col, (cell_name, cell) in enumerate(cells.items()):
            out = trace[sample, 2 + 2*col] / supply
            wave = out if slot.rise else 1 - out
            times = crossings(rel, wave, .5)
            status = "ok"
            if len(times) != expected:
                status = "lost" if len(times) < expected else "extra"
            elif wave[0] > .1 or (wave[-1] > .1 if slot.width else wave[-1] < .9):
                status = "level"
            elif np.max(wave) < .9:
                status = "runt"
            elif times[0] < inputs[0]:
                status = "early"
            row = dict(corner=name, cell=cell_name, enable_ps=period/2 + cell.skew_ps,
                       edge="rise" if slot.rise else "fall", input_ps=slot.arrival,
                       output_ps="", slew_ps="", input_ff="", kind=slot.kind,
                       width_ps=slot.width, output_width_ps="", status=status, settle_ps="")
            if len(times) == expected:
                row["output_ps"] = round(times[0], 3)
                if slot.width:
                    row["output_width_ps"] = round(times[1] - times[0], 3)
                elif status == "ok":
                    lo = crossings(rel, wave, .2)
                    hi = crossings(rel, wave, .8)
                    if len(lo) != 1 or len(hi) != 1:
                        row["status"] = "reversal"
                    else:
                        row["slew_ps"] = round(hi[0] - lo[0], 3)
                        row["settle_ps"] = round(crossings(rel, wave, .9)[-1], 3)
            if slot.kind == "phase":
                # The data source supplies gate charge through the zero-volt probe.
                current = trace[sample, 3 + 2*col]
                charge = np.trapezoid(current, rel)
                row["input_ff"] = round(abs(charge) * 1000 / supply, 3)
            yield row


def save(path, rows):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reuse", action="store_true", help="rescore the saved transient vectors")
    parser.add_argument("--corner", choices=CORNERS, help="run one corner only")
    args = parser.parse_args()
    check_models()
    rows = []
    for name, corner in CORNERS.items():
        if args.corner and name != args.corner:
            continue
        slots = stimulus(corner)
        batches = {name: slots}
        if name == "ss":
            # Separate the pulse train to avoid a timestep failure in the
            # long SS transient. Both stimuli start with the same held zero.
            first = next(i for i, slot in enumerate(slots) if slot.kind == "pulse")
            batches = {name: slots[:first], "ss_pulses": slots[first:]}
        results = []
        for folder, batch in batches.items():
            trace = simulate(name, batch, CELLS, 4, BUILD / folder, args.reuse)
            results.extend(measure(name, batch, CELLS, trace))
        save(BUILD / name / "arrivals.csv", results)
        rows.extend(results)
        print(f"{name} {len(slots)} slots, {len(results)} measurements", flush=True)
    if not args.corner:
        save(BUILD / "arrivals.csv", rows)


if __name__ == "__main__":
    main()
