"""Compare phase and skew tables against connected arithmetic transients."""

import argparse
from bisect import bisect_right
from collections import Counter
import json
from math import ceil
from pathlib import Path
from statistics import mean
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fitted.fit import BUILD, SURF, collect, digest, key, predict, write
from fitted.measure import CORNERS, edges, output, read_raw, simulate, stage, sweep
from arithmetic import add2
from pulses.chain import spine

sys.path.insert(0, str(SURF.parents[1] / "wave-array/surfing"))
import graph

CASES = ("add2", "links", "mul2", "carry")
CARRY = [0,127,15,71,120,99,35,28,7,43,84,78,49,85,42,31]


def carry():
    """Three full adders, with the carry between slices loaded by the next slice."""
    net = graph.Network("fa")
    net.inputs = list(range(7))
    net.levels = [0]*7
    cin = 6
    bits = []
    for i in range(3):
        s, cin = net.add([i, i+3, cin])
        bits.append(s)
    return net.finish([*bits, cin])


def connected(name, corner):
    """Supply binary data to launch converters and terminate with storing receivers."""
    circuit = carry() if name == "carry" else graph.build("mul2")
    c = CORNERS[corner]
    words = CARRY if name == "carry" else add2.WORDS
    period = add2.SETTINGS[corner]["period"]
    clocks = [500 + j*period for j in range(len(words))]
    def pins(i):
        return f"n{i}"

    inputs = list(map(pins, circuit["inputs"]))
    outputs = list(map(pins, circuit["outputs"]))
    levels = [[] for _ in range(circuit["depth"])]
    for node in circuit["nodes"]:
        levels[node["level"]-1].append((pins(node["id"]), node["op"], *map(pins,node["args"])))
    loads = [len(inputs), *map(len, levels)]
    lines = ['.include "../../../../surfing/io/io.spice"',
             f"Vclear clear 0 PWL(0 {c.volts} 100p {c.volts} 130p 0)",
             add2.pwl("clk", clocks, c.volts, period/2),
             spine(len(loads), loads=loads, short=True)]
    all_pins = list(inputs)
    for bit, arg in enumerate(inputs):
        values = [((word >> bit) & 1)*c.volts for word in words]
        data = [f"Vd{bit} d{bit} 0 PWL(0 {values[0]}"]
        for j in range(1,len(words)):
            t = clocks[j] - period/4
            data.append(f"+ {t-15}p {values[j-1]} {t+15}p {values[j]}")
        lines.extend(["\n".join(data)+")", f"Xtx{bit} d{bit} f0 {arg}t {arg}f vdd surf_tx"])
    taps = [f"f{i+1}" for i in range(len(levels))]
    for tap, gates in zip(taps, levels, strict=True):
        for out, op, *args in gates:
            pins_in = " ".join(rail for a in args for rail in add2.rails(a))
            lines.append(f"X{out} {pins_in} {tap} {out}t {out}f vdd {op}")
            all_pins.append(out)
    for bit, out in enumerate(outputs):
        lines += [f"Xrx{bit} {out}t {out}f clear q{bit} vdd surf_rx", f"Cq{bit} q{bit} 0 6f"]
    names = list(taps)
    for pin in all_pins:
        for r in add2.rails(pin):
            lines.append(f"C{r} {r} 0 {3 if pin in outputs else 1}f")
            names.append(r)
    time, samples = simulate(corner, name, lines, names, clocks[-1]+3*period)
    return (levels, inputs, outputs, taps, words, time, samples)


def fixture(name, corner, reuse=False):
    if name not in ("links", "add2"):
        return connected(name, corner)
    args = next(a for a in add2.trials() if a["name"] == f"{corner}_{name}")
    levels = add2.stages(args.get("links",0))
    taps = [f"f{j}" for j in range(len(levels))]
    if reuse:
        path = add2.BUILD / args["name"]
        deck, stop = add2.deck(**args)
        if path.with_suffix(".sp").read_text() != deck:
            raise ValueError(f"stale deck {path}")
        time, samples = read_raw(path.with_suffix(".raw"), stop)
    else:
        time, samples = add2.simulate(**args, work=BUILD)
        (BUILD / (args["name"]+".raw")).unlink()
    return levels, add2.INPUTS, add2.OUTPUTS, taps, add2.WORDS, time, samples


def pulses(time, samples, pair, supply, count):
    events = []
    for bit, rail in zip([1,0], pair):
        values = samples[rail]
        low, mid, high = [edges(time, values, supply*q) for q in (.2,.5,.8)]
        for rise, fall, peak in zip(mid["rise_ps"], mid["fall_ps"], mid["peak_v"], strict=True):
            i = bisect_right(low["rise_ps"], rise)
            j = bisect_right(high["rise_ps"], rise)
            if not i or peak < .9*supply or j == len(high["rise_ps"]) or high["rise_ps"][j] > fall:
                raise ValueError(f"bad pulse at {rail} {rise} ps, peak {peak} V")
            slew = high["rise_ps"][j] - low["rise_ps"][i-1]
            events.append([rise, fall-rise, str(bit), slew])
    if len(events) != count:
        raise ValueError(f"expected {count} events at {pair}, got {len(events)}")
    events.sort()
    if any(a[0]+a[1] >= b[0] for a,b in zip(events,events[1:])):
        raise ValueError(f"overlapping pulses at {pair}")
    return events


def measure(name, corner, reuse=False):
    levels, inputs, outputs, taps, words, time, samples = fixture(name, corner, reuse)
    voltage = CORNERS[corner].volts
    fast = [pulses(time, samples, [tap], voltage, len(words)) for tap in taps]
    nets = inputs + [gate[0] for stage_ in levels for gate in stage_]
    data = {net:pulses(time, samples, add2.rails(net), voltage, len(words)) for net in nets}
    for i, word in enumerate(words):
        expected = ((word&7) + ((word>>3)&7) + (word>>6) if name == "carry"
                    else graph.reference("add2" if name == "links" else name, word))
        for bus, wanted in ((inputs,word), (outputs,expected)):
            got = sum(int(data[x][i][2]) << b for b,x in enumerate(bus))
            if got != wanted:
                raise ValueError(f"{name} launch {i}: expected {wanted}, observed {got}")
    return dict(levels=levels, inputs=inputs, outputs=outputs, fast=fast, data=data, words=words)


def gate_event(op, args, tap):
    bits = "".join(a[2] for a in args)
    value = str(int(output(op,bits)))
    enabled = [j for j,b in enumerate(bits) if op != "smaj" or b == value]
    first, *rest = sorted(enabled, key=lambda j: args[j][0])
    last = rest[0] if rest else first
    trigger = args[last][0]
    return bits, value, trigger, trigger-tap, first, trigger-args[first][0], last


def score(run, table):
    levels, outputs, fast, data = (run[k] for k in ("levels", "outputs", "fast", "data"))
    loads = Counter(a for level in levels for g in level for a in g[2:])
    rows = {key(r):r for r in table["cells"]}
    for j in range(len(run["words"])):
        chain = {pin:data[pin][j] for pin in run["inputs"]}
        for level, gates in enumerate(levels):
            tap, tap_width, _, tap_slew = fast[level][j]
            for out, op, *args in gates:
                fo = max(1, loads[out])
                observed = [data[a][j] for a in args]
                bits, bit, t, phase, first, skew, last = gate_event(op, observed, tap)
                row = rows[op,bits,fo]
                rise, width, logic, _ = data[out][j]
                if logic != bit:
                    raise ValueError(f"wrong rail on launch {j}, node {out}")
                d, w = predict(row, phase, first, skew)
                # Feed predicted arrivals forward to measure accumulation independently
                # of the local error using measured inputs at every gate.
                _, _, start, p, early, shift, _ = gate_event(op, [chain[a] for a in args], tap)
                pd, pw = predict(row,p,early,shift)
                chain[out] = (start+pd,pw,logic)
                yield dict(op=op, fanout=fo, level=level+1, terminal=out in outputs,
                           delay=t+d-rise, width=w-width, phase=phase, skew=skew,
                           slew=observed[last][3], input_width=observed[last][1],
                           tap_width=tap_width, tap_slew=tap_slew,
                           rise=start+pd-rise, output_width=pw-width)


def stats(rows, field):
    e = [r[field] for r in rows]
    a = sorted(map(abs,e))
    return dict(bias_ps=round(mean(e),3), mae_ps=round(mean(a),3),
                p95_ps=round(a[ceil(.95*len(a))-1],3), max_ps=round(max(a),3))


def errors(rows):
    end = [r for r in rows if r["terminal"]]
    return dict(delay=stats(rows,"delay"), width=stats(rows,"width"),
                end_rise=stats(end,"rise"), end_width=stats(end,"output_width"))


def span(rows, field):
    values = [r[field] for r in rows]
    return [round(f(values),3) for f in (min,max)]


def skew_errors(base, fitted):
    probes = [r for group in collect(base).values() for r in group if r["shift"] == 100]
    good = [r for r in probes if r["valid"]]
    result = dict(probes=len(probes), failures=len(probes)-len(good),
                  measured_skew_ps=span(probes,"skew"))
    for label, table in [("isolated",base), ("phase_only",fitted), ("fitted",fitted)]:
        rows = {key(r):r for r in table["cells"]}
        residuals = []
        for r in good:
            pin = -1 if label == "phase_only" else r["early"]
            d,w = predict(rows[key(r)],r["phase"],pin,r["skew"])
            residuals.append(dict(delay=d-r["delay"], width=w-r["width"]))
        result[label] = dict(delay=stats(residuals,"delay"), width=stats(residuals,"width"))
    return result


def by_group(rows):
    groups = {}
    for label, values in [
            ("launch", [r for r in rows if r["level"] == 1]),
            ("interior_1", [r for r in rows if r["level"] != 1 and not r["terminal"] and r["fanout"] == 1]),
            ("interior_2", [r for r in rows if r["level"] != 1 and r["fanout"] == 2]),
            ("terminal", [r for r in rows if r["terminal"]])]:
        fields = ("phase","skew","slew","input_width","tap_width","tap_slew")
        groups[label] = dict(events=len(values), ranges_ps={k:span(values,k) for k in fields},
                             delay=stats(values,"delay"), width=stats(values,"width"))
    return groups


def extremes(rows):
    """Describe observed residuals at the two ends of each waveform distribution."""
    result = {}
    for field in ("phase", "skew", "slew", "input_width", "tap_width", "tap_slew"):
        data = [r for r in rows if field != "skew" or r["op"] != "sbuf"]
        ordered = sorted(data, key=lambda r:r[field])
        q = len(ordered)//4
        # Include all ties at the sample quartile so gate order cannot pick the result.
        groups = {"low":[r for r in data if r[field] <= ordered[q-1][field]],
                  "high":[r for r in data if r[field] >= ordered[-q][field]]}
        result[field] = {label:dict(events=len(group), range_ps=span(group,field),
                                     delay=stats(group,"delay"), width=stats(group,"width"))
                         for label,group in groups.items()}
    return result


def summary(corner):
    path = BUILD / f"{corner}.json"
    fitted = json.loads(path.read_text())
    base = json.loads((SURF / f"cells/{corner}.json").read_text())
    rows = []
    circuits = {}
    for name in CASES:
        run = json.loads((BUILD/corner/f"{name}.json").read_text())
        current = list(score(run,fitted))
        rows.extend(current)
        circuits[name] = dict(launches=len(run["words"]), levels=len(run["levels"]),
                              events=len(current), output_events=sum(r["terminal"] for r in current),
                              isolated=errors(list(score(run,base))), fitted=errors(current))
    return dict(table_sha256=digest(path), held_out=skew_errors(base,fitted),
                circuits=circuits, fitted_groups=by_group(rows), waveform_quartiles=extremes(rows))


def report():
    sources = ("arithmetic/add2.py", "pulses/chain.py", "pulses/chain.spice",
               "io/io.spice", "fitted/verify.py", "../../wave-array/surfing/graph.py")
    return dict(source_sha256={p:digest(SURF/p) for p in sources},
                corners={corner:summary(corner) for corner in CORNERS})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corner", choices=(*CORNERS,"report"))
    parser.add_argument("names", nargs="*")
    parser.add_argument("--reuse", action="store_true")
    options = parser.parse_args()
    corner = options.corner
    if corner == "report":
        write(BUILD / "validation.json", report())
        sys.exit()
    sweep.fetch_models()
    (BUILD/corner).mkdir(parents=True, exist_ok=True)
    for name in options.names or CASES:
        if name not in CASES:
            parser.error(f"unknown circuit {name}")
        if name in ("mul2","carry"):
            stage(BUILD/corner, corner)
        print(corner, name, flush=True)
        run = measure(name, corner, options.reuse)
        write(BUILD/corner/f"{name}.json",run)
