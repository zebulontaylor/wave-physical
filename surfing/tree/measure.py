"""Measure two-stage pulse distribution driving active dual-rail gates."""

from argparse import ArgumentParser
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
sys.path.insert(0, str(SURF.parent))
from surfing import sweep
from surfing.pulses.chain import spine
from surfing.tile.shared import stage
from surfing.tile.trace import read_raw, edges, events, rising, widths
from surfing.tree.tree import distribute

BUILD = sweep.BUILD / "tree"
CORNERS = {"tt": (1.8, 25, 1000), "ff": (1.95, -40, 700), "ss": (1.4, -40, 3000)}
WIDTHS = (32, 64, 10)
WORDS = (0, 0xffffffff, 0xa5a5a5a5)
# The middle tap drives a full bank. Perturb its halves in opposite directions.
CASES = {
    "nominal": ((1, 1), 0),
    "wires": ((.5, 1.5), 0),
    "threshold": ((1, 1), 25),
    "pruned": ((1, 1), 0),
}
CELLS = ("cells/dual.spice", "io/io.spice", "pulses/chain.spice")


def perturb(mv):
    """Apply opposite signed DELVTO shifts to NMOS and PMOS in both branches."""
    commands, values = [], []
    if mv:
        for b, sign in enumerate((-1, 1)):
            for inv in [f"b{b}", *(f"l{j}" for j in range(4*b, 4*b+4))]:
                for device, shift in (("n", mv), ("p", -mv)):
                    param = f"@m.xh1_{inv}.x{device}.mfet[delvto]"
                    value = sign*shift/1000
                    commands += [f"alter {param} = {value}", f"print {param}"]
                    values.append(value)
    return commands, values


def drivers(level, k):
    if level == 1:
        return [k//2]
    return [2*k, 2*k+3]


def bank(level, length, prune):
    """Each transmitter feeds two buffers. Ten XORs sample adjacent input bits."""
    nodes = [f"f{level}"]
    pins = [f"u{level}p{k}" for k in range(WIDTHS[level])]
    tree, counts = distribute(nodes[0], f"h{level}_", pins, 64, tx=level == 0,
                              length=length if level == 1 else 1, prune=prune)
    nodes += [f"h{level}_b{b}" for b in range(counts["branches"])]
    lines = [tree]
    connected = {i for j in range(WIDTHS[2]) for i in drivers(2, j)}
    for k, pin in enumerate(pins):
        true, false = f"t{level}o{k}", f"n{level}o{k}"
        nodes.extend([pin, true, false])
        if level == 0:
            cell = f"Xtx{k} d{k} {pin} {true} {false} vdd surf_tx"
            cap = 1
        elif level == 1:
            cell = f"Xb{k} t0o{k//2} n0o{k//2} {pin} {true} {false} vdd sbuf"
            cap = 1 if k in connected else 8
        else:
            a, b = drivers(level, k)
            cell = f"Xa{k} t1o{a} n1o{a} t1o{b} n1o{b} {pin} {true} {false} vdd sxor"
            cap = 8
        lines += [cell, f"C{true} {true} 0 {cap}f", f"C{false} {false} 0 {cap}f"]
    return lines, nodes, counts


def deck(corner, trial):
    vdd, temp, period = CORNERS[corner]
    length, mv = CASES[trial]
    roots = [200 + i*period for i in range(len(WORDS))]
    step = {"tt": 4, "ff": 2.5, "ss": 10}[corner]
    stop = roots[-1]+1.25*period+1
    body = ["Loaded assist timing tree", ".option scale=1u klu", f".temp {temp}",
            ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
            '.include "models.spice"', '.include "and.spice"',
            *(f'.include "{Path(p).name}"' for p in CELLS), f"Vdd vdd 0 {vdd}",
            sweep.source("clk", "clk 0", roots, period/2, [vdd]*len(roots)),
            spine(len(WIDTHS), short=True)]
    for k in range(WIDTHS[0]):
        points = ["0 0"]
        for j in range(1, len(WORDS)):
            t = roots[j]-period/4
            before = vdd*(WORDS[j-1] >> k & 1)
            after = vdd*(WORDS[j] >> k & 1)
            points.append(f"{t-15}p {before} {t+15}p {after}")
        body.append(f"Vd{k} d{k} 0 PWL({' '.join(points)})")
    nodes, banks = ["clk"], []
    for level in range(len(WIDTHS)):
        lines, pins, counts = bank(level, length, trial == "pruned")
        nodes.extend(pins)
        body.extend(lines)
        banks.append(counts)
    for start in range(0, len(nodes), 20):
        body.append(".save "+" ".join(f"v({n})" for n in nodes[start:start+20]))
    commands, expected = perturb(mv)
    body += [".control", "set num_threads=1", *commands, f"tran {step}p {stop}p 0 {step}p",
             "write trace.raw all", "quit", ".endc", ".end", ""]
    source = "\n".join(body)
    meta = dict(roots_ps=roots, step_ps=step, stop_ps=stop, supply_v=vdd, temperature_c=temp,
                period_ps=period, length_scale=length, shift_mv=mv, counts=banks,
                deck_sha256=sha256(source.encode()).hexdigest())
    return source, meta, expected


def simulate(corner, trial):
    source, _, _ = deck(corner, trial)
    dest = BUILD/f"{corner}_{trial}"
    stage(dest, corner)
    for p in CELLS:
        (dest/Path(p).name).write_bytes((SURF/p).read_bytes())
    (dest/"run.sp").write_text(source)
    (dest/"trace.raw").unlink(missing_ok=True)
    subprocess.run(["ngspice", "-b", "-n", "run.sp", "-o", "run.log"], cwd=dest,
                   check=True, stdout=subprocess.DEVNULL,
                   env={**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"})
    if not (dest/"trace.raw").exists():
        raise RuntimeError(f"missing trace in {dest}")
    print(f"Simulated {corner} {trial}", flush=True)


def span(values):
    return [round(min(values), 3), round(max(values), 3)]


def pulses(time, voltage, vdd, expected, name):
    """Require a complete pulse at 20%, 50% and 80%, reaching 90% supply."""
    if max(voltage[0], voltage[-1]) > .1*vdd:
        raise ValueError(f"{name} starts or ends active")
    low, mid, high = [edges(time, voltage, fraction*vdd) for fraction in (.2, .5, .8)]
    for trace in (low, mid, high):
        if len(rising(trace)) != expected or len(trace["fall_ps"]) != expected:
            raise ValueError(f"{name} missing or extra pulse")
    if min(mid["peak_v"]) < .9*vdd:
        raise ValueError(f"{name} runt pulse")
    rise = [b-a for a, b in zip(rising(low), rising(high), strict=True)]
    fall = [b-a for a, b in zip(high["fall_ps"], low["fall_ps"], strict=True)]
    if min(rise+fall) <= 0:
        raise ValueError(f"{name} edges out of order")
    return mid, rise, fall


def expected_bit(level, index, word):
    if level == 0:
        return word >> index & 1
    if level == 1:
        return word >> (index//2) & 1
    return (word >> index ^ word >> (index+1)) & 1


def bank_stats(level, time, volts, meta, incoming):
    vdd = meta["supply_v"]
    roots = meta["roots_ps"]
    period = meta["period_ps"]

    def pin(node, invert=False):
        vector = volts[node]
        if invert:
            vector = [vdd-v for v in vector]
        return pulses(time, vector, vdd, len(roots), node)

    tap = pin(f"f{level}")[0]
    branch = [rising(pin(f"h{level}_b{b}", True)[0])
              for b in range(meta["counts"][level]["branches"])]
    arrivals = [[] for _ in roots]
    delays, stage1, stage2, widths_ps, rise, fall, peaks = [], [], [], [], [], [], []
    data_phase, data_width = [], []
    inlet_phase, overlap, outgoing = [], [], []
    for k in range(WIDTHS[level]):
        trace, tr, tf = pin(f"u{level}p{k}")
        widths_ps.extend(widths(trace))
        rise.extend(tr)
        fall.extend(tf)
        peaks.extend(trace["peak_v"])
        parent = branch[k//(16 if level == 0 else 32)]
        rails = [f"t{level}o{k}", f"n{level}o{k}"]
        traces = {node: edges(time, volts[node], vdd/2) for node in rails}
        for name, record in traces.items():
            if (max(volts[name][0], volts[name][-1]) > .1*vdd or
                    min(record["peak_v"], default=vdd) < .9*vdd):
                raise ValueError(f"runt or incomplete data pulse on {name}")
        data = events(rails, traces)
        if [e[2] for e in data] != [expected_bit(level, k, word) for word in WORDS]:
            raise ValueError(f"wrong rail sequence at {level}/{k}")
        outgoing.append(data)
        for j, stamp in enumerate(rising(trace)):
            if not roots[j] < rising(tap)[j] < parent[j] < stamp < roots[j]+period:
                raise ValueError(f"misaligned pulse at {level}/{k}")
            if abs(data[j][0]-stamp) >= period/2 or data[j][1] <= 0:
                raise ValueError(f"misaligned data at {level}/{k}")
            if level:
                inputs = [incoming[i][j] for i in drivers(level, k)]
                latest = max(e[0] for e in inputs)
                earliest_end = min(e[0]+e[1] for e in inputs)
                inlet_phase.append(latest-stamp)
                overlap.append(earliest_end-latest)
                if earliest_end <= latest or data[j][0] <= latest:
                    raise ValueError(f"disjoint or noncausal data at {level}/{k}")
            data_phase.append(data[j][0]-stamp)
            data_width.append(data[j][1])
            arrivals[j].append(stamp)
            delays.append(stamp-rising(tap)[j])
            stage1.append(parent[j]-rising(tap)[j])
            stage2.append(stamp-parent[j])
    return dict(tap_delay_ps=span([a-b for a, b in zip(rising(tap), roots, strict=True)]),
                tap_width_ps=span(widths(tap)), insertion_ps=span(delays),
                branch_ps=span(stage1), leaf_ps=span(stage2),
                skew_ps=[round(max(a)-min(a), 3) for a in arrivals],
                width_ps=span(widths_ps), rise_20_80_ps=span(rise), fall_80_20_ps=span(fall),
                min_peak_v=round(min(peaks), 5), data_minus_pulse_ps=span(data_phase),
                data_width_ps=span(data_width), events=len(delays),
                last_input_minus_pulse_ps=span(inlet_phase) if level else None,
                input_overlap_ps=span(overlap) if level else None), outgoing


def measure(corner, trial):
    source, meta, expected = deck(corner, trial)
    dest = BUILD/f"{corner}_{trial}"
    if (dest/"run.sp").read_text() != source:
        raise ValueError(f"changed deck in {dest}")
    for p in CELLS:
        if (dest/Path(p).name).read_bytes() != (SURF/p).read_bytes():
            raise ValueError(f"changed include {p}")
    log = (dest/"run.log").read_text().lower()
    if any(message in log for message in ("error", "warning", "aborted")):
        raise RuntimeError(f"check {dest}/run.log")
    applied = [float(row.split()[-1]) for row in log.splitlines() if "[delvto]" in row]
    if applied != expected:
        raise ValueError(f"wrong threshold shifts in {dest}")
    time, volts = read_raw(dest/"trace.raw", meta["stop_ps"])
    clock = pulses(time, volts["clk"], meta["supply_v"], len(WORDS), "clk")[0]
    if rising(clock) != meta["roots_ps"]:
        raise ValueError("clock disagrees with scheduled launches")
    meta["banks"] = []
    incoming = []
    for i in range(len(WIDTHS)):
        stats, incoming = bank_stats(i, time, volts, meta, incoming)
        meta["banks"].append(stats)
    meta["includes_sha256"] = {p.name: sha256(p.read_bytes()).hexdigest()
                               for p in sorted(dest.glob("*.spice"))}
    return meta


def hashes():
    paths = ("tree/tree.py", "tree/measure.py", "sweep.py", "models.sha256", "and.spice",
             "tile/shared.py", "tile/trace.py", "pulses/chain.py", *CELLS)
    return {name: sha256((SURF/name).read_bytes()).hexdigest() for name in paths}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--read", action="store_true", help="measure matching saved transients")
    args = parser.parse_args()
    sweep.fetch_models()
    start = hashes()
    raw = subprocess.check_output(["ngspice", "-v"], text=True)
    version = next(line.split()[1] for line in raw.splitlines() if "ngspice-" in line)
    result = dict(source_sha256=start, revision=sweep.REV, ngspice=version, words=WORDS, cases={})
    for corner in CORNERS:
        trials = result["cases"][corner] = {}
        for trial in CASES:
            if not args.read:
                simulate(corner, trial)
            trials[trial] = measure(corner, trial)
    if start != hashes():
        raise ValueError("source changed during characterization")
    dest = BUILD/"results.json"
    dest.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n")
    print(dest)


if __name__ == "__main__":
    main()
