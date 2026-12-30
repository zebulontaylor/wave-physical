"""Expose the reset nodes of 73 loaded gates driven by measured TT tile waveforms."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from surfing.optimized.archive import demand, design_for
from surfing.optimized.rates import dump
from surfing.optimized.recovery.study import ROOT, VDD, intervals, sources
from surfing.optimized.run import BUILD, simulate, stage_deck
from surfing.model import Pulse, enable, validate
from surfing.tile.measure import check_q
from surfing.tile.trace import edges, events, payload_sha256, read_raw

PROBES = (512, 1664, 1779)
INTERNAL = ("gt", "gf", "xt.pre", "xf.pre")
CASES = ("400ps_d70", "400ps_d70_stress")
MARGINS = ("full_guard_margin_ps", "guard_margin_ps", "ready_to_trigger_ps", "ready_window_ps")


def identify(graph):
    """Retain every load through the receivers, including reconvergent branches."""
    keep = set(PROBES)
    for node in graph["nodes"]:
        if keep.intersection(node["args"]):
            keep.add(node["id"])
    boundary = {i for n in graph["nodes"] if n["id"] in keep for i in n["args"]} - keep
    outputs = {j: i for j, i in enumerate(graph["outputs"]) if i in keep}
    return sorted(keep), sorted(boundary), outputs


def rails(ids):
    return [f"{prefix}{i}" for i in ids for prefix in "tn"]


def deck(d, time, signals):
    keep, drivers, outputs = identify(d["graph"])
    parts = [d["deck"].split("Vclk clk", 1)[0]]
    inputs = rails(drivers) + [f"f{i}" for i in keep]
    for pin in inputs:
        parts.append(sources(pin, list(zip(time, signals[pin], strict=True))))
    # Reuse every selected instance, wire, RX and Q load from the full circuit.
    tags = {"Vclear", *(f"Xg{i}" for i in keep), *(f"Cwire{pin}" for pin in rails(keep)),
            *(f"Xrx{j}" for j in outputs), *(f"Cq{j}" for j in outputs)}
    for line in d["deck"].splitlines():
        if line and line.split()[0] in tags:
            parts.append(line)
            tags.remove(line.split()[0])
    demand(not tags, f"missing circuit lines {tags}")
    pins = [*inputs, *rails(keep), *(f"q{j}" for j in outputs),
            *(f"xg{i}.{name}" for i in keep for name in INTERNAL)]
    for start in range(0, len(pins), 20):
        parts.append(".save " + " ".join(f"v({k})" for k in pins[start:start+20]))
    parts.extend([".control", "set num_threads=1", f"tran 1p {d['source']['stop_ps']}p 0 1p",
                  "write trace.raw all", "quit", ".endc", ".end", ""])
    return dict(d, deck="\n".join(parts))


def compare(case, run):
    base = HERE.parent / "rates" / f"fanout_tt_tile_taper_wn1.15_{case}.json"
    report = json.loads(base.read_bytes())
    d = design_for(report)
    g = d["graph"]
    keep, drivers, outputs = identify(g)
    raw = BUILD / "rates/tt" / case / "trace.raw"
    demand(payload_sha256(raw) == report["samples_sha256"], "changed boundary measurements")
    source_time, source = read_raw(raw, d["source"]["stop_ps"])
    spec = deck(d, source_time, source)
    dest = ROOT / f"cone_{case}"
    if run:
        stage_deck(spec, dest)
        simulate(dest)
    demand((dest / "run.sp").read_text() == spec["deck"], "stale probe")
    time, signals = read_raw(dest / "trace.raw", d["source"]["stop_ps"])
    half = {pin:edges(time, v, VDD/2) for pin,v in signals.items() if not pin.startswith("xg")}
    errors = []
    measured = {pin:edges(source_time, source[pin], VDD/2) for pin in rails([*drivers,*keep])}
    for pin in [*rails(keep), *(f"q{j}" for j in outputs)]:
        original = measured[pin] if pin in measured else edges(source_time, source[pin], VDD/2)
        for field in ("rise_ps", "fall_ps"):
            for a, b in zip(original[field], half[pin][field], strict=True):
                errors.append((abs(a-b), pin, a, b))
    pins = dict(q=[f"q{j}" for j in outputs], outputs=[(f"t{i}", f"n{i}") for i in outputs.values()])
    values = [sum(((row["word"] >> pin) & 1) << j for j,pin in enumerate(outputs))
              for row in report["q"]]
    q = check_q(time, signals, half, pins, values, [row["time_ps"] for row in report["q"]], VDD)
    data = {i:[Pulse(bit,t,w) for t,w,bit in events((f"t{i}", f"n{i}"), half)]
            for i in [*drivers,*keep]}
    full = {i:[Pulse(bit,t,w) for t,w,bit in events((f"t{i}", f"n{i}"), measured)]
            for i in [*drivers,*keep]}
    curves, loads = validate(g, json.loads((HERE.parents[1] / "fitted/tt.json").read_bytes()))
    details = {}
    markers = []
    for i in keep:
        node = g["nodes"][i-len(g["inputs"])]
        drive, guards, reference, patterns = [], [], [], []
        for j in range(len(values)):
            args = [data[a][j] for a in node["args"]]
            original = [full[a][j] for a in node["args"]]
            bits = "".join(str(p.bit) for p in args)
            demand(bits == "".join(str(p.bit) for p in original), "different boundary data")
            guard = curves[node["op"], bits, max(1,loads[i])]["recovery_ps"]
            bit, t, width, _ = enable(node["op"], args)
            drive.append((round(t,3), width, bit))
            guards.append(guard)
            reference.append(enable(node["op"], original)[1])
            patterns.append(bits)
        local = dict(yt=signals[f"t{i}"], yf=signals[f"n{i}"])
        local.update({f"xg.{p}":signals[f"xg{i}.{p}"] for p in INTERNAL})
        result = intervals(time, local, drive, guards, measure_window=True)
        demand(result["valid_pulses"], f"failed pulse at gate {i}")
        for index,row in enumerate(result["intervals"]):
            spacing = reference[index+1] - reference[index]
            row.update(pattern=patterns[index], next_pattern=patterns[index+1],
                       full_spacing_ps=round(spacing,3), table_guard_ps=guards[index],
                       full_guard_margin_ps=round(spacing-guards[index],3))
            markers.append(dict(gate=i, launch=index+1, **row))
        if i in PROBES:
            details[str(i)] = result
    err, pin, t0, t1 = max(errors)
    complete = [row for row in markers if row["ready_to_trigger_ps"] is not None]
    return dict(case=case, source_sha256=report["samples_sha256"],
                deck_sha256=sha256(spec["deck"].encode()).hexdigest(),
                samples_sha256=payload_sha256(dest / "trace.raw"), gates=len(keep),
                boundary_pairs=len(drivers), output_indices=list(outputs), q=q,
                crossings=len(errors), worst_crossing=dict(pin=pin, full_ps=t0, local_ps=t1,
                                                         error_ps=round(err,3)),
                gate_ids=keep, by_gate={k:[row[k] for row in markers] for k in MARGINS},
                intervals=len(markers), table_misses=sum(x["guard_margin_ps"] < 0 for x in markers),
                full_table_misses=sum(x["full_guard_margin_ps"] < 0 for x in markers),
                full_minimum_table_margin=min(markers, key=lambda x:x["full_guard_margin_ps"]),
                minimum_table_margin=min(markers, key=lambda x:x["guard_margin_ps"]),
                minimum_observed_spare=min(complete, key=lambda x:x["ready_to_trigger_ps"]),
                minimum_ready_window=min(markers, key=lambda x:x["ready_window_ps"]),
                incomplete=[row for row in markers if row["ready_to_trigger_ps"] is None],
                probes=details)


def audit(rows):
    """Check the originating tile, projected Q bits and all 365 reset budgets."""
    demand([row["case"] for row in rows] == list(CASES), "missing recovery case")
    for row in rows:
        path = HERE.parent / "rates" / f"fanout_tt_tile_taper_wn1.15_{row['case']}.json"
        source = json.loads(path.read_bytes())
        demand(source["samples_sha256"] == row["source_sha256"], "changed tile")
        gates, drivers, outputs = identify(design_for(source)["graph"])
        demand(row["gate_ids"] == gates and row["gates"] == len(gates) and
               row["boundary_pairs"] == len(drivers) and row["output_indices"] == list(outputs),
               "different probe cone")
        for q, original in zip(row["q"], source["q"], strict=True):
            word = sum(((original["word"] >> out) & 1) << j for j,out in enumerate(outputs))
            demand(q["word"] == word and q["time_ps"] == original["time_ps"]
                   and q["stable_ps"][0] < q["time_ps"] < q["stable_ps"][1], "wrong local read")
        crossing = row["worst_crossing"]
        demand(round(abs(crossing["full_ps"]-crossing["local_ps"]),3) == crossing["error_ps"],
               "inconsistent crossing error")
        stats = row["by_gate"]
        count = len(source["q"])-1
        demand(row["intervals"] == len(gates)*count and
               all(len(stats[k]) == row["intervals"] for k in MARGINS), "missing intervals")
        for key, field in zip(MARGINS[:2], ("full_table_misses", "table_misses")):
            demand(row[field] == sum(v < 0 for v in stats[key]), "wrong warning count")
        demand(len(row["incomplete"]) == stats["ready_to_trigger_ps"].count(None),
               "missing reset failure")
        minima = ("full_minimum_table_margin", "minimum_table_margin",
                  "minimum_observed_spare", "minimum_ready_window")
        for key, field in zip(MARGINS, minima, strict=True):
            event = row[field]
            k = gates.index(event["gate"])*count + event["launch"]-1
            demand(min(v for v in stats[key] if v is not None) == stats[key][k] == event[key],
                   "unmatched minimum")
        for gate in PROBES:
            detail = row["probes"][str(gate)]
            demand(detail["valid_pulses"] and len(detail["intervals"]) == count,
                   "invalid gate pulses")
            for j, interval in enumerate(detail["intervals"]):
                k = gates.index(gate)*count+j
                demand(all(interval[field] == stats[field][k] for field in MARGINS),
                       "wrong probe interval")
                for prefix in ("", "full_"):
                    margin = round(interval[prefix+"spacing_ps"]-interval["table_guard_ps"],3)
                    demand(margin == interval[prefix+"guard_margin_ps"], "wrong guard")
                if interval["ready_ps"] is not None:
                    budget = interval["elapsed_ps"]+interval["ready_to_trigger_ps"]
                    demand(abs(budget-interval["spacing_ps"]) <= .002, "wrong recovery budget")


def main(run, capture):
    archive = HERE / "cones.json"
    if run or capture:
        rows = [compare(case, run) for case in CASES]
        if run:
            dump(ROOT / "cones.json", rows)
        if capture:
            demand(rows == json.loads((ROOT / "cones.json").read_bytes()), "changed local waveforms")
            audit(rows)
            dump(archive, rows)
    else:
        rows = json.loads(archive.read_bytes())
    audit(rows)
    for row in rows:
        print(row["case"], "fitted warnings", row["table_misses"], "unready",
              len(row["incomplete"]), "largest edge error", row["worst_crossing"]["error_ps"])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", action="store_true")
    p.add_argument("--capture", action="store_true")
    main(**vars(p.parse_args()))
