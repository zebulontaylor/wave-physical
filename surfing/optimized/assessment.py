"""Compare measured arithmetic events with each gate's local timing pulse."""

from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE.parents[2] / "wave-eda")]
from surfing.model import Pulse, enable, validate
from surfing.tile.trace import edges, events, payload_sha256, read_raw


def assessments(d, time, signals):
    """Use observed pin crossings for trigger times and fitted limits for margins."""
    path = HERE.parent / "fitted" / f"{d['corner']}.json"
    g = d["graph"]
    curves, loads = validate(g, json.loads(path.read_bytes()))
    analog = {name: edges(time, vector, d["supply_v"]/2)
              for name, vector in signals.items() if name.startswith(("n", "t", "f"))}
    n = len(d["source"]["words"])
    data = {}
    for i in range(len(g["inputs"]) + len(g["nodes"])):
        data[i] = [Pulse(bit, t, w) for t, w, bit in events((f"t{i}", f"n{i}"), analog)]
        if len(data[i]) != n:
            raise ValueError(f"missing or extra event on {i}")
    minima = {}

    def limit(key, dt):
        if key not in minima or dt < minima[key]["ps"]:
            minima[key] = dict(ps=round(dt, 3), gate=i, launch=j, op=op)

    for gate in g["nodes"]:
        i, op = gate["id"], gate["op"]
        fast = analog[f"f{i}"]
        ready = last = None
        for j, output in enumerate(data[i]):
            args = [data[a][j] for a in gate["args"]]
            bit, trigger, span, _ = enable(op, args)
            if bit != output.bit:
                raise ValueError(f"wrong arithmetic on {i} launch {j}")
            pattern = "".join(str(p.bit) for p in args)
            row = curves[op, pattern, max(1, loads[i])]
            start, stop = fast["rise_ps"][j], fast["fall_ps"][j]
            limit("trigger_to_output", output.rise_ps - trigger)
            limit("enabled", span)
            limit("fitted_overlap", span - row["min_overlap_ps"])
            # Simultaneously high inputs and local assist are necessary
            # for assistance. Unassisted gates can still produce a pulse.
            limit("assist_overlap", min(stop, trigger+span) - max(start, trigger))
            if ready is not None:
                limit("fitted_recovery", trigger-ready)
                limit("input_gap", min(p.rise_ps for p in args)-last)
            ready = trigger + row["recovery_ps"]
            last = max(p.fall for p in args)

    products = [gate["id"] for gate in g["nodes"] if gate["level"] == 1]
    active = [gate["id"] for gate in g["nodes"] if gate["op"] != "sbuf"]
    boundaries = []
    for j in range(1, n):
        first = min(data[i][j].rise_ps for i in products)
        final = max(data[i][j].rise_ps for i in products)
        old = {i: data[i][j-1] for i in active}
        live = [i for i, p in old.items() if p.rise_ps < first and p.fall > final]
        later = [i for i, p in old.items() if p.rise_ps > final]
        old_output = min(data[i][j-1].rise_ps for i in g["outputs"])
        row = dict(launch=j, product_span_ps=[first, final],
                   before_first_old_output_ps=round(old_output-final, 3),
                   old_arithmetic_high=len(live), old_arithmetic_pending=len(later))
        if live:
            i = max(live, key=lambda k: min(first-old[k].rise_ps, old[k].fall-final))
            row["witness"] = dict(gate=i, bit=old[i].bit, rise_ps=old[i].rise_ps,
                                  fall_ps=round(old[i].fall, 3))
        boundaries.append(row)
    return dict(fitted_sha256=sha256(path.read_bytes()).hexdigest(), gates=len(g["nodes"]),
                products=len(products), minima=minima, boundaries=boundaries)


def three_words(d, time, signals):
    """Find arithmetic pulses from two older words throughout a new TX rise span."""
    g = d["graph"]
    ids = [node["id"] for node in g["nodes"] if node["op"] != "sbuf"]
    data = {}
    for i in set(ids + g["inputs"] + g["outputs"]):
        pair = (f"t{i}", f"n{i}")
        trace = {p: edges(time, signals[p], d["supply_v"]/2) for p in pair}
        data[i] = [Pulse(bit, t, w) for t, w, bit in events(pair, trace)]
    spans = []
    for launch in range(2, len(d["source"]["words"])):
        rises = [data[i][launch].rise_ps for i in g["inputs"]]
        first, last = min(rises), max(rises)
        older = []
        for j in (launch-2, launch-1):
            high = [i for i in ids if data[i][j].rise_ps < first and data[i][j].fall > last]
            pending = [i for i in ids if data[i][j].rise_ps > last]
            earliest = min(data[i][j].rise_ps for i in g["outputs"])
            row = dict(launch=j, old_arithmetic_high=len(high), old_arithmetic_pending=len(pending),
                       before_first_old_output_ps=round(earliest-last, 3))
            if high:
                gate = max(high, key=lambda i: min(first-data[i][j].rise_ps, data[i][j].fall-last))
                event = data[gate][j]
                row["witness"] = dict(gate=gate, bit=event.bit, rise_ps=event.rise_ps,
                                      fall_ps=round(event.fall, 3))
            older.append(row)
        spans.append(dict(launch=launch, input_span_ps=[first, last], older=older))
    return spans


def nominal():
    """Measure the same gate windows in the three two-period controls."""
    from surfing.optimized.archive import demand, design_for
    from surfing.optimized.run import BUILD
    data = {}
    for corner, period in (("tt", 800), ("ff", 550), ("ss", 2450)):
        label = f"tile_taper_wn1.15_{period}ps"
        report = json.loads((HERE / f"fanout_{corner}_{label}.json").read_bytes())
        d = design_for(report)
        trace = BUILD / "fanout" / corner / label / "trace.raw"
        demand(payload_sha256(trace) == report["samples_sha256"], "different transient")
        measurement = assessments(d, *read_raw(trace, d["source"]["stop_ps"]))
        measurement["samples_sha256"] = report["samples_sha256"]
        data[corner] = measurement
    path = HERE / "rates" / "nominal.json"
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    print(path)


if __name__ == "__main__":
    nominal()
