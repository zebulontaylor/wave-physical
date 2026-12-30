"""Test a driver-load and majority-input correction without modifying the replay tables."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
import json
from pathlib import Path
from statistics import mean
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fitted.fit import BUILD, HERE, SURF, digest, key, predict, write
from fitted.verify import CASES, CORNERS, gate_event, graph, pulses, read_raw
from tile.trace import payload_sha256


def calibrate(corner, rows):
    """Use only the independent extension sweeps, never the arithmetic traces."""
    lag_samples = []
    loaded = defaultdict(dict)
    for case in json.loads((BUILD/corner/"extra.json").read_text()):
        op, args, out = case["op"], case["inputs"], case["out"]
        bits, _, start, phase, first, skew, _ = gate_event(op,args,case["tap"])
        delay,_ = predict(rows[op,bits,2 if op == "smaj" else 1],phase,first,skew)
        error = out[0] - start - delay
        if op == "smaj":
            pair,_ = predict(rows[op,"110",2],phase,first,skew)
            lag_samples.append((max(x[0] for x in args)-start,error,pair,delay))
        else:
            index = case["phase"], case["extra"], case["width"]
            loaded[op][index] = (error, mean(x[1] for x in args), out[1])

    def loss(fraction):
        return mean((error-min(1,lag/(pair*fraction))*(pair-delay))**2
                    for lag,error,pair,delay in lag_samples)

    params = dict(lag_fraction=min([i/100 for i in range(5,151)],key=loss))
    for op,samples in loaded.items():
        extra = mean(a[0]-samples[phase,0,width][0] for (phase,load,width),a in samples.items() if load)
        nominal = mean(a[1] for (_,load,width),a in samples.items() if width == 100 and not load)
        delta = []
        for (phase,load,width),(_,x,y) in samples.items():
            _,x0,y0 = samples[phase,load,100]
            delta.append((x-x0,y-y0))
        # The reset feedback sets a lower width limit. Shortening a pulse
        # has a different slope from stretching it above the nominal width.
        slopes = []
        for sign in (-1,1):
            side = [(x,y) for x,y in delta if sign*x > 0]
            slopes.append(sum(x*y for x,y in side)/sum(x*x for x,y in side))
        params[op] = dict(extra_delay_ps=extra, nominal_ps=nominal, slopes=slopes,
                          low_ps=min(x for x,y in delta), high_ps=max(x for x,y in delta))
    return params


def estimate(rows, params, op, args, tap, fo, extra):
    bits, value, start, phase, first, skew, _ = gate_event(op,args,tap)
    delay,width = predict(rows[op,bits,fo],phase,first,skew)
    if params and op == "smaj" and len(set(bits)) == 1 and max(a[0] for a in args) > start:
        # A late third input leaves only one evaluation branch conducting.
        i = max(range(3), key=lambda j:args[j][0])
        mixed = bits[:i] + str(1-int(bits[i])) + bits[i+1:]
        pair,_ = predict(rows[op,mixed,fo],phase,first,skew)
        f = min(1,(args[i][0]-start)/(pair*params["lag_fraction"]))
        delay += f*(pair-delay)
    elif params and op in ("sbuf","sxor"):
        p = params[op]
        delay += extra*p["extra_delay_ps"]
        delta = mean(a[1] for a in args)-p["nominal_ps"]
        width += min(p["high_ps"],max(p["low_ps"],delta))*p["slopes"][int(delta>0)]
    return start+delay,width,value


def raw_run(name):
    report = json.loads((SURF/"tile"/f"{name}.json").read_text())
    source = report["source"]
    path = BUILD.parent/"tile"/name/"trace.raw"
    if payload_sha256(path) != report["samples_sha256"]:
        raise ValueError(f"trace differs from archived measurement: {name}")
    time, values = read_raw(path,source["stop_ps"])
    net = graph.build("dot4")
    failed = report.get("failure",{}).get("nodes",[])
    run = dict(inputs=net["inputs"], outputs=net["outputs"], words=source["words"],
               data={}, leaves={}, levels=[[] for _ in range(net["depth"])],
               samples_sha256=report["samples_sha256"], failed=failed)
    for gate in net["nodes"]:
        run["levels"][gate["level"]-1].append((gate["id"],gate["op"],*gate["args"]))
    for i in range(len(net["inputs"])+len(net["nodes"])):
        pair = [f"t{i}",f"n{i}"]
        if pair != failed:
            run["data"][i] = pulses(time,values,pair,report["supply_v"],len(run["words"]))
        elif i not in net["outputs"]:
            raise ValueError(f"cannot propagate through an unmatched pulse at {i}")
        run["leaves"][i] = pulses(time,values,[f"f{i}"],report["supply_v"],len(run["words"]))
    return run


def compare(run, rows, params):
    levels, data = run["levels"], run["data"]
    loads = Counter(a for level in levels for gate in level for a in gate[2:])
    errors = defaultdict(list)
    witness = []
    branches = []
    for j in range(len(run["words"])):
        chain = {pin:data[pin][j] for pin in run["inputs"]}
        for level,gates in enumerate(levels):
            for out,op,*pins in gates:
                tap = (run["leaves"][out] if "leaves" in run else run["fast"][level])[j][0]
                extra = mean(loads[k] == 2 and k not in run["inputs"] for k in pins)
                observed = [data[a][j] for a in pins]
                args = [chain[a] for a in pins]
                fo = loads[out] or 1
                chain[out] = estimate(rows,params,op,args,tap,fo,extra)
                if out == 474:
                    def overlap(a):
                        return round(min(x[0]+x[1] for x in a)-max(x[0] for x in a),3)
                    witness.append([overlap(observed),overlap(args)])
                if out not in data:
                    continue
                event = data[out][j]
                if event[2] != chain[out][2]:
                    raise ValueError(f"mismatched rail at node {out}, launch {j}")
                local = estimate(rows,params,op,observed,tap,fo,extra)
                if run.get("failed") == ["t474","n474"] and out in (453,464,466) and j in (1,3):
                    # XOR 474 takes 464 and 466. The carry from 453 drives 466.
                    trigger = gate_event(op,observed,tap)[2]
                    branches.append(dict(launch=j,node=out,
                        lag_ps=round(max(a[0] for a in observed)-trigger,3),
                        local_delay_error_ps=round(local[0]-event[0],3),
                        rise_error_ps=round(chain[out][0]-event[0],3),
                        width_error_ps=round(chain[out][1]-event[1],3)))
                errors["local_delay"].append(abs(local[0]-event[0]))
                errors["local_width"].append(abs(local[1]-event[1]))
                if out in run["outputs"]:
                    errors["end_rise"].append(abs(chain[out][0]-event[0]))
                    errors["end_width"].append(abs(chain[out][1]-event[1]))
    result = dict(end_events=len(errors["end_rise"]),mae_ps={k:round(mean(v),3) for k,v in errors.items()})
    if witness:
        result["actual_predicted_overlap_ps"] = witness
    if branches:
        result["branch_errors"] = branches
    return result


def benchmark(corner, raw):
    path = HERE/f"{corner}.json"
    rows = {key(r):r for r in json.loads(path.read_text())["cells"]}
    params = calibrate(corner,rows)
    results = {}
    names = (["dot4","v1b/dot4"] if corner == "tt" else [f"dot4_{corner}"]) if raw else CASES
    for name in names:
        run = raw_run(name) if raw else json.loads((BUILD/corner/f"{name}.json").read_text())
        results[name] = dict(frozen=compare(run,rows,None), extended=compare(run,rows,params))
        if raw:
            results[name]["samples_sha256"] = run["samples_sha256"]
    return dict(table_sha256=digest(path), parameters=params, comparisons=results)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--raw", action="store_true",help="include the archived dot product transients")
    options = parser.parse_args()
    sources = ("extension.py","refine.py")
    result = dict(source_sha256={f"fitted/{p}":digest(HERE/p) for p in sources}, corners={})
    for corner in CORNERS:
        row = benchmark(corner,False)
        if options.raw:
            row["comparisons"].update(benchmark(corner,True)["comparisons"])
        result["corners"][corner] = row
    write(BUILD/"extension.json",result)
