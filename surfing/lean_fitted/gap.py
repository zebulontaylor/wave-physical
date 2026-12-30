"""Replay the most closely spaced pair of inset data pulses and all its loads."""

import argparse
from bisect import bisect_left
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact.design import circuit, drive
from surfing.lean import family
from surfing.lean_fitted.measure import BUILD, HERE, VDD, branch
from surfing.tile import run
from surfing.tile.trace import edges, events, payload_sha256, read_raw, widths

SOURCE = family.BUILD / "cut2_inset_gds_tt_480_d70"
WAVEFORMS = HERE / "gap_inputs.json"
START = 779
CUT_AFTER = 1
TARGETS = (779, 883, 884, 960)
CASES = [(delta, 0, 0) for delta in (0, 20, 40, 55, 65, 70, 75)]
CASES += [(75, 20, 0), (75, 0, 20), (0, 0, -20), (0, 0, -90)]


def cone(g):
    ids, side = {START}, set()
    for n in g["nodes"]:
        if n["id"] in ids or ids.intersection(n["args"]):
            ids.add(n["id"])
            side.update(set(n["args"])-ids)
    return sorted(ids), sorted(side)


def span(a):
    return [round(v, 3) for v in (min(a), median(a), max(a))]


def low_runs(time, a, b, one, zero):
    """Find contiguous sampled spans. Quiet-rail bumps can split a low interval."""
    start, runs = None, []
    for k in range(a,b):
        if max(one[k], zero[k]) < .1*VDD:
            if start is None:
                start = time[k]
        elif start is not None:
            runs.append(time[k-1]-start)
            start = None
    if start is not None:
        runs.append(time[b-1]-start)
    return runs


def read_pair(time, signals, i):
    pair = run.rail(i)
    return events(pair, {pin:edges(time, signals[pin], VDD/2) for pin in pair})


def extract(d):
    source = json.loads((SOURCE/"results.json").read_bytes())
    raw = SOURCE/"trace.raw"
    if (d["deck"] != (SOURCE/"run.sp").read_text() or
            payload_sha256(raw) != source["samples_sha256"] or
            (SOURCE/"dual.spice").read_text() != family.cells(drawn="inset")["dual.spice"]):
        raise ValueError("stale input trace")
    time, signals = read_raw(raw, d["source"]["stop_ps"])
    g = d["graph"]
    cells, side = cone(g)
    data = {i:read_pair(time, signals, i) for i in range(len(g["inputs"])+len(g["nodes"]))}
    levels = [g["inputs"]] + [[int(f[1:]) for f in row] for row in d["pins"]["leaves"][1:]]
    stats, tightest = [], []
    for level, ids in enumerate(levels):
        active, gap, ratio, dark, fast, off = [], [], [], [], [], []
        splits = 0
        for i in ids:
            one, zero = (signals[p] for p in run.rail(i))
            tap = edges(time, signals[f"f{i if level else i//4*4}"], VDD/2)
            for j, ((t, w, _), (next_t, _, _)) in enumerate(zip(data[i], data[i][1:])):
                idle = next_t-(t+w)
                a,b = bisect_left(time,t+w), bisect_left(time,next_t)
                reset = low_runs(time,a,b,one,zero)
                dark.append(max(reset))
                splits += len(reset)>1
                active.append(w)
                gap.append(idle)
                ratio.append(idle/w)
                fast.append(widths(tap)[j])
                off.append(tap["rise_ps"][j+1]-tap["fall_ps"][j])
                tightest.append((round(idle,3),i,j))
        stats.append(dict(level=level, comparisons=len(active), data_width_ps=span(active),
                          data_gap_ps=span(gap), gap_over_width=span(ratio),
                          both_low_ps=span(dark), split_low_intervals=splits,
                          timing_width_ps=span(fast), timing_gap_ps=span(off)))
    gap,i,j = min(tightest)
    if (i,j) != (START,CUT_AFTER):
        raise ValueError("different limiting transition")
    inputs = [f"f{i}" for i in cells] + [p for i in side for p in run.rail(i)]
    return dict(samples_sha256=source["samples_sha256"], deck_sha256=source["deck_sha256"],
                levels=stats, gate=i, launch=j, min_gap_ps=gap,
                time_fs=[round(t*1000) for t in time],
                microvolts={p:[round(v*1e6) for v in signals[p]] for p in inputs},
                nominal={str(i):data[i] for i in cells})


def trim(clock, signal, start, stop, duration):
    """Change time in the middle of a plateau. Preserve both pulse edges."""
    if not duration:
        return clock, signal
    if duration < 0:
        k = bisect_left(clock, (start+stop)//2)
        return clock[:k+1]+[t-duration for t in clock[k:]], signal[:k+1]+signal[k:]
    at = (start+stop-duration)//2
    first = bisect_left(clock, at)
    last = bisect_left(clock, at+duration)
    if (first == 0 or last >= len(clock) or clock[first-1] < start or clock[last] > stop
            or clock[last]-duration <= clock[first-1]):
        raise ValueError("requested change leaves the measured plateau")
    return clock[:first]+[t-duration for t in clock[last:]], signal[:first]+signal[last:]


def plateau(clock, volts, start_ps, stop_ps, high=False):
    lo = bisect_left(clock, round(start_ps*1000))
    hi = bisect_left(clock, round(stop_ps*1000))
    active = [k for k in range(lo,hi)
              if (min(v[k] for v in volts) >= 1620000 if high else max(abs(v[k]) for v in volts) < 180000)]
    if not active or active != list(range(active[0],active[-1]+1)):
        raise ValueError("noncontiguous plateau")
    return clock[active[0]], clock[active[-1]]


def stimulus(samples, cells, side, delta, data_cut, timing_cut):
    clock, waves = samples["time_fs"], samples["microvolts"]
    times = [t/1000 for t in clock]
    marks = {p:edges(times, samples_uv, 900000) for p,samples_uv in waves.items()}
    signals = {}
    def emit(pin, old, level, cut):
        begin, width, _ = old
        on, off = level
        vector = waves[pin]
        t,v = trim(clock, vector, on, off, (delta-cut)*1000)
        if cut:
            a,b = plateau(clock, [vector], begin, begin+width, True)
            t,v = trim(t,v,a,b,cut*1000)
        signals[pin] = (t,v)
    for i in cells:
        pin = f"f{i}"
        rec = marks[pin]
        old = (rec["rise_ps"][1],widths(rec)[1],1)
        new = rec["rise_ps"][2]
        level = plateau(clock,[waves[pin]],rec["fall_ps"][1],new)
        emit(pin,old,level,timing_cut)
    for i in side:
        pins = run.rail(i)
        old,new = events(pins,marks)[1:3]
        level = plateau(clock,[waves[p] for p in pins],old[0]+old[1],new[0])
        for p in pins:
            selected = p == pins[1-old[2]]
            emit(p,old,level,data_cut if selected and i in (623,625,627) else 0)
    lines = []
    for pin,(times,values) in signals.items():
        points = [f"{t}f {v}u" for t,v in zip(times,values,strict=True)]
        lines.append(f"V{pin} {pin} 0 PWL("+points[0])
        lines.extend("+ "+" ".join(points[j:j+8]) for j in range(1,len(points),8))
        lines[-1] += ")"
    return lines


def make_deck(d, samples, settings):
    cells, side = cone(d["graph"])
    keep = {f"Xg{i}" for i in cells}
    keep.update(f"Cwire{p}" for i in cells for p in run.rail(i))
    q = [b for b,i in enumerate(d["graph"]["outputs"]) if i in cells]
    keep.update(f"{s}{b}" for b in q for s in ("Xrx", "Cq"))
    lines = [f"Extracted inset fanout at {START}", ".option scale=1u klu", ".temp 25",
             ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
             '.include "models.spice"', '.include "and.spice"', '.include "dual.spice"',
             '.include "io.spice"', "Vdd vdd 0 1.8", "Vclear clear 0 PWL(0 1.8 100p 1.8 130p 0)"]
    lines.extend(stimulus(samples, cells, side, *settings))
    for line in d["deck"].splitlines():
        if line and line.split()[0] in keep:
            lines.append(line)
            keep.remove(line.split()[0])
    if keep:
        raise ValueError(f"missing instances {keep}")
    for i in cells:
        lines.append(f".save v(t{i}) v(n{i}) v(f{i}) v(xg{i}.gt) v(xg{i}.gf)")
    for i in side:
        lines.append(f".save v(t{i}) v(n{i})")
    for bit in q:
        lines.append(f".save v(q{bit})")
    stop = d["source"]["stop_ps"] - settings[0]
    lines.extend([".control", "set num_threads=1", f"tran 2p {stop}p 0 2p",
                  "write trace.raw all", "quit", ".endc", ".end", ""])
    return "\n".join(lines), stop


def stage(d, source, folder, case):
    text, stop = make_deck(d, source, case)
    folder.mkdir(parents=True, exist_ok=True)
    family.stage(folder, "tt")
    (folder / "dual.spice").write_text(family.cells(drawn="inset")["dual.spice"])
    (folder / "io.spice").write_bytes((HERE.parent/"io/io.spice").read_bytes())
    (folder / "run.sp").write_text(text)
    run.simulate(folder)
    return stop


def pair_marks(gate, records, time, signals):
    """Separate output reset from recovery on the two evaluation drains."""
    i = gate["id"]
    previous, current = records[i][1:3]
    first, width, _ = previous
    fast = edges(time, signals[f"f{i}"], VDD/2)
    args = [records[a][2] for a in gate["args"]]
    word = sum(x[2] << k for k,x in enumerate(args))
    trigger, _ = branch(gate["op"],word,[[r,r+w] for r,w,_ in args])
    begin = min(fast["rise_ps"][2], *(a[0] for a in args))
    last = max(fast["fall_ps"][1], *(records[a][1][0]+records[a][1][1] for a in gate["args"]))
    start = bisect_left(time, first)
    end = bisect_left(time, current[0])
    one,zero = (signals[p] for p in run.rail(i))
    gt,gf = (signals[f"xg{i}.g{p}"] for p in "tf")
    low = [time[k] for k in range(start,end) if max(one[k],zero[k]) < .1*VDD]
    up = [time[k] for k in range(start,end) if min(gt[k],gf[k]) > .9*VDD]
    ready = sorted(set(low).intersection(up))
    def delay(seq, ref):
        return round(seq[0]-ref,3) if seq else None
    def guard(seq, ref):
        return round(ref-seq[0],3) if seq else None
    def sample(k):
        return dict(time_ps=round(time[k],3), outs_v=[round(one[k],5),round(zero[k],5)],
                    drains_v=[round(gt[k],5),round(gf[k],5)])
    first_enable = bisect_left(time,trigger)
    minimum_reset = min(range(start,end),key=lambda k:max(one[k],zero[k]))
    return dict(width_ps=width, gap_ps=round(current[0]-first-width,3),
                last_control_fall_ps=round(last,3), next_input_ps=begin, next_enable_ps=trigger,
                at_best_return=sample(minimum_reset), before_enable=sample(first_enable-1),
                first_ready=sample(bisect_left(time,ready[0])) if ready else None,
                min_pair_v=round(max(one[minimum_reset],zero[minimum_reset]),5),
                max_drain_min_v=round(max(min(gt[k],gf[k]) for k in range(start,end)),5),
                reset_before_enable=bool(ready and ready[0] < trigger),
                drain_recharged_after_control_ps=delay(up,last),
                low_after_fall_ps=delay(low,first+width),
                both_low_ps=round(low[-1]-low[0],3) if low else None,
                drains_high_ps=round(up[-1]-up[0],3) if up else None,
                ready_to_earliest_input_ps=guard(ready,begin),
                ready_to_enable_ps=guard(ready,trigger),
                simultaneous_reset_ps=round(ready[-1]-ready[0],3) if ready else None)


def results(d, samples, folder, case):
    text, stop = make_deck(d, samples, case)
    if (folder/"run.sp").read_text() != text:
        raise ValueError(f"stale deck in {folder}")
    raw = folder/"trace.raw"
    time, signals = read_raw(raw, stop)
    cells, side = cone(d["graph"])
    nodes = {n["id"]:n for n in d["graph"]["nodes"]}
    records = {i:read_pair(time, signals, i) for i in cells+side}
    wrong, reset, runts, unsettled = [], [], [], []
    failures, receivers = {}, {}
    shifts = []
    for i in cells:
        series = records[i]
        if [e[2] for e in series] != [e[2] for e in samples["nominal"][str(i)]]:
            wrong.append(i)
            failures[str(i)] = series
            continue
        for j,((r,w,bit),(old,width,_)) in enumerate(zip(series,samples["nominal"][str(i)],strict=True)):
            shifts.append(round(r-old+(case[0] if j>=2 else 0),3))
            peak = max(signals[run.rail(i)[1-bit]][bisect_left(time,r):bisect_left(time,r+w)])
            if peak < .9*VDD:
                runts.append([i,j,round(peak,5)])
        one, zero = (signals[pin] for pin in run.rail(i))
        for j, ((r,w,_),(next_r,_,_)) in enumerate(zip(series,series[1:])):
            if not any(max(one[k],zero[k]) < .1*VDD
                       for k in range(bisect_left(time,r+w),bisect_left(time,next_r))):
                reset.append([i,j])
            if j == CUT_AFTER:
                mark = pair_marks(nodes[i],records,time,signals)
                if mark["ready_to_earliest_input_ps"] is None or mark["ready_to_earliest_input_ps"] < 0:
                    unsettled.append(i)
    selected = {str(i):pair_marks(nodes[i],records,time,signals) for i in TARGETS if i not in wrong}
    for bit,gate in enumerate(d["graph"]["outputs"]):
        if gate in cells:
            q = edges(time,signals[f"q{bit}"],VDD/2)
            receivers[f"q{bit}"] = dict(gate=gate, rise_ps=q["rise_ps"], fall_ps=q["fall_ps"])
    return dict(advance_ps=case[0], input_cut_ps=case[1], tap_cut_ps=case[2],
                deck_sha256=sha256(text.encode()).hexdigest(), samples_sha256=payload_sha256(raw),
                wrong_rails=wrong, no_return_low=reset, runts=runts,
                failed_pulses=failures, receiver_edges=receivers,
                unready_by_earliest_input=unsettled, rise_error_ps=span(shifts), gates=selected)


def sweep(d, samples, simulate=False):
    family.sweep.fetch_models()
    records = []
    with TemporaryDirectory(dir=BUILD) as temp:
        family.stage(Path(temp), "tt")
        hashes = {name:sha256((Path(temp) / name).read_bytes()).hexdigest()
                  for name in ("models.spice", "and.spice")}
        hashes["dual.spice"] = sha256(family.cells(drawn="inset")["dual.spice"].encode()).hexdigest()
        hashes["io.spice"] = sha256((HERE.parent / "io/io.spice").read_bytes()).hexdigest()
        for j,case in enumerate(CASES):
            folder = Path(temp) if simulate else BUILD / f"gap{j}"
            if simulate:
                stage(d, samples, folder, case)
            if any(sha256((folder / key).read_bytes()).hexdigest() != value
                   for key,value in hashes.items()):
                raise ValueError(f"changed library at {folder}")
            row = results(d, samples, folder, case)
            print(case, row["rise_error_ps"], row["no_return_low"], flush=True)
            records.append(row)
    return dict(inputs_sha256=sha256(WAVEFORMS.read_bytes()).hexdigest(), includes_sha256=hashes,
                cells=cone(d["graph"])[0], trials=records)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--extract", action="store_true", help="check the original connected tile trace")
    parser.add_argument("--simulate", action="store_true", help="run the extracted cone in ngspice")
    args = parser.parse_args()
    design = drive(circuit("cut2",480),70)
    traces = json.loads(WAVEFORMS.read_bytes())
    BUILD.mkdir(parents=True, exist_ok=True)
    if args.extract:
        if json.loads(json.dumps(extract(design))) != traces:
            raise ValueError("changed tile trajectory")
    else:
        report = sweep(design, traces, args.simulate)
        (BUILD / "gap.json").write_text(json.dumps(report,indent=2,allow_nan=False)+"\n")
