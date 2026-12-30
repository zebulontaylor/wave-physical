"""Locate voltage excursions and the two bits that bound a common read phase."""

from argparse import ArgumentParser
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.lean import archive, groups
from surfing.tile.measure import expected
from surfing.tile.trace import edges, events, payload_sha256, read_raw


def envelope(t, signals, names):
    def extreme(which):
        voltage, name = which((which(signals[n]), n) for n in names)
        return dict(pin=name, volts=round(voltage,6), ps=round(t[signals[name].index(voltage)],3))
    return dict(minimum=extreme(min), maximum=extreme(max))


def timing_minimum(r, t, signals):
    """Keep the weakest timing pulse and its neighboring samples at the chosen step."""
    traces = {pin:edges(t,signals[pin],r["supply_v"]/2)
              for level in r["pins"]["leaves"] for pin in level}
    weak,level,pin,j = min((peak,i,p,j) for i,bank in enumerate(r["pins"]["leaves"])
                           for p in bank for j,peak in enumerate(traces[p]["peak_v"]))
    trace = traces[pin]
    start,end = trace["rise_ps"][j],trace["fall_ps"][j]
    k = max((k for k,x in enumerate(t) if start<x<end),key=signals[pin].__getitem__)
    threshold = .9*r["supply_v"]
    counts = [x for tr in traces.values() for x in tr["peak_v"]]
    return dict(pin=pin, level=level, launch=j, peak_v=weak, crossings=trace,
                pulses=len(counts), below_target=sum(x<threshold for x in counts),
                within_10mv=sum(threshold<=x<threshold+.010 for x in counts),
                time_ps=[round(x,4) for x in t[k-2:k+3]],
                voltage_v=[round(v,7) for v in signals[pin][k-2:k+3]])


def pulse_failures(r, t, signals):
    """Scan every timing leaf and gate after a rejection at the first bad pin."""
    traces = {n:edges(t,v,r["supply_v"]/2) for n,v in signals.items() if n[0] in "ftn"}
    weak = []
    for level,pins in enumerate(r["pins"]["leaves"]):
        peaks = [(min(traces[p]["peak_v"],default=0),p) for p in pins]
        missing = [x for x in peaks if x[0] < .9*r["supply_v"]]
        if missing:
            peak,pin = min(missing)
            weak.append(dict(level=level, count=len(missing), pin=pin, minimum_v=peak))
    g = archive.connected.circuit(r["variant"],r["source"]["period_ps"])["graph"]
    truth = [expected(g,w) for w in r["source"]["words"]]
    lost = []
    for n in g["nodes"]:
        i = n["id"]
        want = [w[i] for w in truth]
        have = [p[2] for p in events((f"t{i}",f"n{i}"),traces)]
        if have != want:
            lost.append(dict(gate=i, level=n["level"], op=n["op"], expected=want, observed=have))
    return dict(weak_timing_leaves=weak, wrong_outputs=lost)


def limits(case, folder=None):
    r = json.loads((archive.HERE/"traces"/f"{case}.json").read_bytes())
    shift = r["read_shift_ps"]
    base = case.removesuffix(f"_s{shift}")
    f = (folder or archive.BUILD/base)/"trace.raw"
    digest = payload_sha256(f)
    if digest != r["samples_sha256"]:
        raise ValueError(f"Unexpected samples in {f}")
    t, signals = read_raw(f, r["source"]["stop_ps"])
    report = dict(samples_sha256=digest)
    for group, prefixes in (("data","tn"), ("timing","fcb"), ("q","q")):
        names = [n for n in signals if n[0] in prefixes]
        report[group] = envelope(t, signals, names)
    if r["name"] == "tile":
        report["timing_minimum"] = timing_minimum(r,t,signals)
        if "outputs" in r:
            report["read_groups"] = groups.analyze(r,t,signals)
        else:
            report["diagnostics"] = pulse_failures(r,t,signals)
    if r.get("q"):
        candidates = []
        roots = r["edges"]["clk"]["rise_ps"]
        for j, (root, q) in enumerate(zip(roots, r["q"], strict=True)):
            for bit, name in enumerate(r["pins"]["q"]):
                value = q["word"] >> bit & 1
                def ready(x):
                    return x >= .9*r["supply_v"] if value else x <= .1*r["supply_v"]
                before = max(i for i,x in enumerate(t) if x < q["time_ps"])
                after = before+1
                while before > 0 and ready(signals[name][before-1]):
                    before -= 1
                while after+1 < len(t) and ready(signals[name][after+1]):
                    after += 1
                candidates.append(dict(launch=j, pin=name, from_ps=round(t[before]-root,3),
                                   to_ps=round(t[after]-root,3)))
        report["latest_settle"] = max(candidates, key=lambda x:x["from_ps"])
        report["first_change"] = min(candidates, key=lambda x:x["to_ps"])
    return report


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("case", nargs="+", choices=archive.CASES)
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    result = json.dumps({name:limits(name) for name in args.case}, indent=2, allow_nan=False)
    if args.out:
        args.out.write_text(result+"\n")
    else:
        print(result)
