"""Test a direct spine driver on the 16-level cone for one tile output."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.sync.registered import BUILD, HERE, buffered_spine, design, graph, run, simulate
from surfing.sync.check import budgets, check_changes, slews, transitions
from surfing.tile.measure import check_pair, expected, payload_sha256, span
from surfing.tile.trace import edges, events, read_raw, rising, widths
from surfing.reference.measure import band


def circuit(corner="tt", period=1100, *, direct=True, words=None):
    """Keep the clock tree and both register banks, but evaluate only sums[0]."""
    if words is None:
        words = run.analog("tile")[:4]
    d = design("tile", corner, period, words=words, direct=direct)
    g = d["graph"]
    result = g["outputs"][0]
    live = {result}
    for n in reversed(g["nodes"]):
        if n["id"] in live:
            live.update(n["args"])
    selected = [n for n in g["nodes"] if n["id"] in live]
    inputs = sorted(live.intersection(g["inputs"]))
    front, _, tail = d["deck"].partition("Xb0_delay ")
    text = [front]
    for n in range(1, 40):
        text.append(f"Vzero{n} q{n} 0 0")
    for n in sorted(set(range(64)) - set(inputs)):
        text.append(f"Cd{n} d{n} 0 5f")

    # The low bit of the first dot uses row 0 and column 0. Their transmitters
    # share the first and third clock branches. Only the first spine needs
    # every stage. The other three retain their launch shapers.
    for k, root in enumerate(d["clock"]["drivers"]):
        depth = g["depth"]+1 if k == 0 else 3
        prefix = f"b{k}_"
        text.append(buffered_spine(depth, prefix, root=root, direct=direct, short=True, wn=.95))
        for j in range(depth):
            if j == 0:
                ids = [i for i in inputs if i//16 == k]
            else:
                ids = [n["id"] for n in selected if n["level"] == j and k == 0]
            tap = f"{prefix}{j}"
            if ids:
                tree, _ = run.distribute(tap, f"p{k}_{j}_", [f"f{i}" for i in ids], 64, tx=j == 0)
                text.append(tree)
            else:
                text.append(f"Cpad{tap} {tap} 0 14f")
            text.append(f".save v({tap})")
    for i in inputs:
        text.append(f"Xtx{i} d{i} f{i} t{i} n{i} vdd surf_tx")
    for n in selected:
        i = n["id"]
        args = " ".join(pin for x in n["args"] for pin in run.rail(x))
        text.append(f"Xg{i} {args} f{i} t{i} n{i} vdd {n['op']}")
    removed = Counter(x for n in g["nodes"] if n["id"] not in live for x in n["args"])
    for i in sorted(live):
        cap = 3 if i == result else 1+5*removed[i]
        for net in run.rail(i):
            text.append(f"Cwire{net} {net} 0 {cap}f")
        text.append(f".save v(t{i}) v(n{i}) v(f{i})")
    text.extend([f"Xrx0 t{result} n{result} clear q0 vdd surf_rx", "Cq0 q0 0 6f",
                 ".save v(clk) v(q0)", ".control", tail.split(".control\n", 1)[1]])
    d["deck"] = "\n".join(text)
    d["active"] = sorted(live)
    d["tx"] = inputs
    return d


def measure(d, dest):
    if (dest / "run.sp").read_text() != d["deck"]:
        raise ValueError("changed cone")
    source, vdd = d["source"], d["supply_v"]
    words, period = source["words"], source["period_ps"]
    path = dest / "trace.raw"
    time, signals = read_raw(path, source["stop_ps"])
    traces = {k:edges(time, z, vdd/2) for k,z in signals.items()}
    roots = rising(traces["clk"])
    if roots != [period*(i+1) for i in range(len(words))]:
        raise ValueError("wrong launch times")
    truth = [expected(d["graph"], w) for w in words]
    data = {}
    for i in d["active"]:
        pulses = data[i] = events(run.rail(i), traces)
        if [x[-1] for x in pulses] != [bits[i] for bits in truth]:
            raise ValueError(f"wrong value at {i}")
        check_pair(run.rail(i), pulses, signals, time, vdd)
        for node in (f"t{i}", f"n{i}", f"f{i}"):
            if min(traces[node]["peak_v"], default=vdd) < .9*vdd:
                raise ValueError(f"runt on {node}")
        if len(rising(traces[f"f{i}"])) != len(roots):
            raise ValueError(f"missing or extra fast pulse at {i}")
    tree = d["clock"]
    reads = [x+.9*period for x in roots]
    metrics = {k:[] for k in ("clock_high", "clock_low", "tx_lead", "tx_trail",
                                "setup", "hold", "input_setup", "input_hold")}
    slew = []
    for node in tree["leaves"]:
        clk = traces[node]
        if len(rising(clk)) != len(roots):
            raise ValueError(f"clock edges lost at {node}")
        metrics["clock_high"].extend(widths(clk))
        metrics["clock_low"].extend(a-b for a,b in zip(rising(clk)[1:], clk["fall_ps"]))
        slew.extend(slews(time, signals[node], vdd))
    data_slew = slews(time, signals["q0"], vdd)
    for i in d["tx"]:
        actual = rising(traces[tree["launch"][i]])
        active = transitions(edges(time, signals[f"f{i}"], .1*vdd))
        if [ev[-1] for ev in active] != [1,0]*len(words):
            raise ValueError(f"bad TX count on {i}")
        data_slew.extend(slews(time, signals[f"ext{i}"], vdd))
        for j, word in enumerate(words):
            val, before, after = band(time, signals[f"ext{i}"], actual[j], vdd)
            q, start, stop = band(time, signals[f"d{i}"], reads[j], vdd)
            if val != (word >> i & 1) or val != q:
                raise ValueError(f"launch error on bit {i}, word {j}")
            metrics["input_setup"].append(actual[j]-before)
            metrics["input_hold"].append(after-actual[j])
            metrics["tx_lead"].append(active[2*j][0]-start)
            metrics["tx_trail"].append(stop-active[2*j+1][0])

    output = d["graph"]["outputs"][0]
    values = [0, 0] + [graph.reference("tile", w)&1 for w in words[:-2]]
    clocks = rising(traces[tree["capture"][0]])
    check_changes("out0", traces["out0"], values, clocks, reads)
    check_changes("q0", traces["q0"], values, [0, 0, *(x[0] for x in data[output][:-2])], clocks)
    for j, want in enumerate(values):
        val, start, stop = band(time, signals["q0"], clocks[j], vdd)
        q, _, _ = band(time, signals["out0"], reads[j], vdd)
        if val != want or q != want:
            raise ValueError(f"wrong captured sums[0] at clock {j}")
        metrics["setup"].append(clocks[j]-start)
        metrics["hold"].append(stop-clocks[j])
    limits = json.loads((HERE/"limits.json").read_text())[d["corner"]+"_tree"]
    for kind, points in (("clock", slew), ("data", data_slew)):
        if min(points) < limits["min_slew_ps"] or max(points) > limits["max_"+kind+"_slew_ps"]:
            raise ValueError(f"{kind} slew outside Liberty range")
    slack = {k:round(min(metrics[k])-v,3) for k,v in budgets(period, limits).items()}
    if min(slack.values()) < 0:
        raise ValueError(f"negative margin in ps: {slack}")
    lead = [round(data[output][j][0]-max(data[i][j+1][0] for i in d["tx"]), 3)
            for j in range(len(words)-1)]
    archive = ["clk", *tree["leaves"], "q0", "out0",
               *(pin for i in d["tx"]+[output] for pin in run.rail(i))]
    return dict(source=source, useful=d["useful"], output_id=output, input_ids=d["tx"],
                gates=len(d["active"])-len(d["tx"]), capture=values[2:],
                before_old_output_ps=lead, clock_slew_ps=span(slew), data_slew_ps=span(data_slew),
                measured_ps={k:span(v) for k,v in metrics.items()}, worst_slack_ps=slack,
                deck_sha256=sha256(d["deck"].encode()).hexdigest(), samples_sha256=payload_sha256(path),
                edges={k:traces[k] for k in archive})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reuse", action="store_true")
    parser.add_argument("--out", type=Path, default=BUILD/"quick1100")
    args = parser.parse_args()
    d = circuit()
    if not args.reuse:
        args.out.mkdir(parents=True, exist_ok=False)
        simulate(d, args.out)
    result = measure(d, args.out)
    (args.out/"cone.json").write_text(json.dumps(result, indent=2, allow_nan=False)+"\n")
    print(result["worst_slack_ps"], "ps")
