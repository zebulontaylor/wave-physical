"""Retain the fan-in of selected gates and the first load cell on every cut branch."""

import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from surfing.extracted.network import pin_names
from surfing.extracted.run import BUILD, circuit_options, simulate, stage, trial, tune
from surfing.extracted.check import gate_inputs, issue, logic
from surfing.tile.measure import expected, payload_sha256
from surfing.tile.trace import edges, events, read_raw
from surfing.wires import build


def cone(d, routing, targets, stop):
    """Limit secondary switching by grounding each omitted input to a load cell."""
    if d["annotation"].get("coupled"):
        raise ValueError("the cone cut requires grounded inter-net capacitance")
    cells, nets = routing["cells"], routing["nets"]
    active = {f"xg{i}" for i in targets}
    frontier = list(active)
    while frontier:
        cell = frontier.pop()
        for net in cells[cell][1].values():
            for key, direction in nets[net].items():
                owner = key.partition(":")[0]
                if direction == "output" and owner in cells and owner not in active:
                    frontier.append(owner)
                    active.add(owner)

    selected = {net for cell in active for net in cells[cell][1].values()}
    loads = {key.partition(":")[0] for net in selected for key in nets[net] if ":" in key}
    names = pin_names(routing)
    keep = {names[key] for net in selected for key in nets[net]} | selected
    lines = d["deck"].replace("\n+ ", " ").splitlines()
    connections = defaultdict(list)
    for line in lines:
        if line.startswith("R"):
            _, a, b, _ = line.split()
            connections[a].append(b)
            connections[b].append(a)
    stack = list(keep)
    while stack:
        for node in connections[stack.pop()]:
            if node not in keep:
                stack.append(node)
                keep.add(node)
    output = []
    for line in lines:
        if line.startswith("X"):
            args = line.split()
            cell = args[0].lower()
            if cell not in loads:
                continue
            kind, conn = cells[cell]
            pins = build.PINS["inv" if kind == "tree_inv" else kind].split()
            for j, pin in enumerate(pins, 1):
                if conn[pin] not in selected and build.direction(kind, pin) == "input":
                    args[j] = "0"
            output.append(" ".join(args))
        elif line.startswith(("C", "R")) and not line.startswith("Connected "):
            if line.split()[1] in keep:
                output.append(line)
        elif line.startswith("V") and line.split()[1] not in selected | {"vdd"}:
            continue
        elif line.startswith(("Connected ", ".include ", ".option ", ".param ", ".temp ", "V")):
            output.append(line)
    signals = ["clk"]
    for cell in sorted(active):
        if cell.startswith(("xg", "xtx")):
            for pin, net in cells[cell][1].items():
                alias = names[f"{cell}:{pin}"]
                signals.append(alias if alias in keep and not d["annotation"].get("ideal") else net)
                if pin in ("launch", "fast"):
                    signals.append(alias)
    signals = sorted(set(signals))
    for i in range(0, len(signals), 24):
        output.append(".save " + " ".join(f"v({pin})" for pin in signals[i:i+24]))
    step = d["step_ps"]
    output.extend([".control", "set num_threads=1", ".endc", f".tran {step}p {stop}p 0 {step}p", ".end", ""])
    return dict(d, deck="\n".join(output), active_cells=len(active), load_cells=len(loads-active))


def overlaps(node, truth, traces, ideal):
    """Associate inputs by launch, including repeated and mixed polarities."""
    inputs = []
    for index, arg in enumerate(node["args"]):
        if ideal:
            pair = [f"t{arg}", f"n{arg}"]
        else:
            pair = [f"pin_xg{node['id']}_{'ab'[index]}{suffix}" for suffix in "tf"]
        if any(len(traces[n]["rise_ps"]) != len(traces[n]["fall_ps"]) for n in pair):
            return {}
        pulses = events(pair, traces)
        if [bit for _, _, bit in pulses] != [bits[arg] for bits in truth]:
            return {}
        inputs.append(pulses)
    if truth[0][node["id"]] == truth[1][node["id"]]:
        return {}
    return {bits[node["id"]]: round(min(t+w for t, w, _ in pulses) -
                                    max(t for t, _, _ in pulses), 3)
            for bits, pulses in zip(truth, zip(*inputs, strict=True), strict=True)}


def check_cone(graph, truth, time, signals, traces, vdd, ideal):
    """Check all active driver and input pairs, including quiet XOR rails."""
    drivers = [(int(pin[1:]), (pin, "n"+pin[1:])) for pin in traces if re.fullmatch(r"t\d+", pin)]
    active = {i for i, _ in drivers}
    sinks = [] if ideal else [arg for gate in graph["nodes"] if gate["id"] in active
                             for arg in gate_inputs(gate)]
    result = {}
    for family, pairs in (("drivers", drivers), ("sinks", sinks)):
        failures = {}
        for source, pair in pairs:
            bits = [word[source] for word in truth]
            bad = logic(pair, bits, traces, signals, time, vdd)
            if bad:
                failures[pair[0]] = bad
        result[family] = dict(pairs=len(pairs), failures=failures)
    timing = [name for name in signals if re.fullmatch(r"f\d+", name)]
    bad = {}
    for name in timing:
        reason = issue([name], signals, traces, vdd)
        if reason or len(traces[name]["rise_ps"]) != len(truth):
            bad[name] = dict(reason=reason or "count", peak_v=traces[name]["peak_v"])
    result["timing"] = dict(pins=len(timing), failures=bad,
                            peak_v={n: traces[n]["peak_v"] for n in timing})
    return result


def summary(d, dest, gates, stop):
    if (dest / "run.sp").read_text() != d["deck"]:
        raise ValueError("cone deck mismatch")
    time, signals = read_raw(dest/"trace.raw", stop)
    vdd = d["supply_v"]
    first = d["source"]["rise_ps"]
    if edges(time, signals["clk"], vdd/2)["rise_ps"] != [first, first+d["source"]["period_ps"]]:
        raise ValueError("incorrect launch schedule")
    traces = {pin: dict(**edges(time, volts, vdd/2), max_v=round(max(volts), 5))
              for pin, volts in sorted(signals.items())}
    (dest / "edges.json").write_text(json.dumps(traces, indent=2)+"\n")
    outputs = {}
    truth = [expected(d["graph"], word) for word in d["source"]["words"]]
    for gate in gates:
        node = next(n for n in d["graph"]["nodes"] if n["id"] == gate)
        if node["op"] not in ("sand", "sxor"):
            raise ValueError("overlap measurement requires a two-input gate")
        observed = overlaps(node, truth, traces, d["annotation"].get("ideal"))
        for value, rail in enumerate("nt"):
            pin = f"{rail}{gate}"
            outputs[pin] = dict(overlap_ps=observed.get(value), **traces[pin])
    peaks = {pin: t["max_v"] for pin, t in traces.items() if re.fullmatch(r"[nt]\d+", pin)}
    with (dest / "trace.raw").open("rb") as f:
        version = re.search(rb"ngspice-[\d.]+", f.read(512))[0].decode()
    annotation = d["annotation"]
    fields = ("route", "ideal", "graph_sha256", "spef_sha256", "coupled",
              "drive_sha256", "parallel_gains", "tapered_inverters", "layout_cells",
              "drive_cells", "routed_boost", "tap_budget_ff", "layout_models", "topology",
              "tx_drive_ff", "tx_drive_sha256", "routed_tx", "wide_buffers", "wide_sha256",
              "stretch", "stretch_tx", "double_spine", "spine_drive", "front_wn_um",
              "extra_tx", "wide_xors", "routed_stretch_taps", "routed_data")
    return dict(active_cells=d["active_cells"], load_cells=d["load_cells"],
                annotation={k: annotation[k] for k in fields if k in annotation},
                corner=d["corner"], temperature_c=d["temperature_c"], ngspice=version,
                step_ps=d["step_ps"], source=dict(d["source"], stop_ps=stop), supply_v=vdd,
                outputs=outputs, checks=check_cone(d["graph"], truth, time, signals,
                                                   traces, vdd, d["annotation"].get("ideal")),
                peak_v=peaks, deck_sha256=sha256(d["deck"].encode()).hexdigest(),
                samples_sha256=payload_sha256(dest/"trace.raw"),
                includes_sha256={p.name: sha256(p.read_bytes()).hexdigest()
                                 for p in sorted(dest.glob("*.spice"))})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    circuit_options(parser)
    parser.add_argument("--gates", type=int, nargs="+", default=[469, 483])
    parser.add_argument("--step", type=int, default=5)
    parser.add_argument("--period", type=int, default=1000)
    parser.add_argument("--stop", type=int, default=2550)
    parser.add_argument("--ideal", action="store_true")
    parser.add_argument("--measure-only", action="store_true")
    args = parser.parse_args()
    d = trial(parser, args, count=2, period=args.period)
    routing = json.loads((args.route / "graph.json").read_text())
    d = cone(d, routing, args.gates, args.stop)
    d = tune(d, args.route, args.boost, args.taper, args.tap_budget,
             double=args.double_spine, stretch=args.stretch, drive=args.drive, front=args.front,
             stretch_tx=args.stretch_tx)
    dest = BUILD / args.name
    if not args.measure_only:
        stage(d, dest)
        print(dest, d["active_cells"], d["load_cells"], flush=True)
        simulate(dest)
    result = summary(d, dest, args.gates, args.stop)
    (dest / "results.json").write_text(json.dumps(result, indent=2)+"\n")
    print(result["outputs"])


if __name__ == "__main__":
    main()
