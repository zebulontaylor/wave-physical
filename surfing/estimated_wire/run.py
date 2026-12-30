"""Apply a placement-only RC prediction to one fixed compact dot SPICE deck."""

import argparse
import json
import math
import re
from hashlib import sha256
from pathlib import Path

from surfing.compact_rc.deck import ROUTE, design, digest, layout
from surfing.compact_rc.dot import dot_design, measure, simulate, stage
from surfing.compact_wire.run import stimulus
from surfing.extracted.network import pin_names
from surfing.wires.build import pin_order

HERE = Path(__file__).resolve().parent
TRIAL = ROUTE.parent / "dot4_tight"
WORK = Path("/dev/shm/wavepipe_estimated")
PERIODS = (720, 640, 600)
EXTRA_PERIODS = (560,)
MODES = ("tiny", "placed", "raw")


def signature(obj):
    return sha256(json.dumps(obj, sort_keys=True, allow_nan=False).encode()).hexdigest()


def wire_model(graph, prediction):
    """Use one pi section per sink. Split net C equally among its branches."""
    rc, paths = prediction["rc"], prediction["sink_r"]
    pins = pin_names(graph)
    loaded = {n for n, terms in graph["nets"].items() if len(terms) > 1}
    if rc.keys() != loaded:
        raise ValueError("missing or unexpected estimated net")
    elements, used = [], set()
    total = 0
    for n, net in enumerate(sorted(loaded)):
        terminals = graph["nets"][net]
        (driver,) = (p for p, direction in terminals.items() if direction == "output")
        sinks = sorted(p for p, direction in terminals.items() if direction == "input")
        if rc[net]["driver"] != driver or sorted(rc[net]["sinks"]) != sinks:
            raise ValueError(f"prediction has different terminals on {net}")
        c = rc[net]["cap_ff"]
        if not math.isfinite(c) or c < 0:
            raise ValueError(f"invalid wire C for {net}")
        total += c
        if c:
            elements.append(f"Cest{n} {pins[driver]} 0 {c / 2:.12g}f")
        for j, sink in enumerate(sinks):
            used.add(sink)
            if sink not in paths:
                raise ValueError(f"missing estimated sink {sink}")
            r = paths[sink]
            if not math.isfinite(r) or r < 0:
                raise ValueError(f"invalid wire R for {sink}")
            # Keep distinct probe nodes for even a coincident pair of pins.
            elements.append(f"Rest{n}_{j} {pins[driver]} {pins[sink]} {max(r, 0.001):.12g}")
            if c:
                elements.append(f"Cest{n}_{j} {pins[sink]} 0 {c / (2 * len(sinks)):.12g}f")
    if used != paths.keys():
        raise ValueError("unexpected estimated sink")
    return elements, dict(
        loaded=len(rc),
        resistors=len(used),
        ground_ff=round(total, 6),
        coupling_caps=0,
        prediction_sha256=signature([rc, paths]),
    )


def annotate(d, graph, prediction):
    """Separate signal terminals while preserving external loads and intentional pads."""
    names = pin_names(graph)
    orders = pin_order(graph.get("interfaces"))
    network, stats = wire_model(graph, prediction)
    lines, used = [], set()
    for index, line in enumerate(d["deck"].splitlines()):
        if line.startswith("X"):
            parts = line.split()
            inst = parts[0].lower()
            kind = graph["cells"][inst][0]
            for j, pin in enumerate(orders["inv" if kind == "tree_inv" else kind].split(), 1):
                terminal = f"{inst}:{pin}"
                parts[j] = names[terminal]
                used.add(terminal)
            line = " ".join(parts)
        elif line.startswith("Cpad"):
            inst, _, ref, value = line.split()
            terminal = inst.lower() + ":a"
            used.add(terminal)
            line = f"{inst} {names[terminal]} {ref} {value}"
        elif re.match(r"Cwire|Cb\d+_|Rp\d+_", line):
            continue
        elif index and re.match("[RC]", line) and not line.startswith("Cq"):
            raise ValueError(f"unaccounted device {line}")
        elif line == ".control":
            lines.extend(network)
            extra = sorted(v for v in names.values() if v.startswith(("pin_xg", "pin_xrx", "pin_xtx")))
            for i in range(0, len(extra), 24):
                lines.append(".save " + " ".join(f"v({p})" for p in extra[i : i + 24]))
        lines.append(line)
    if used != names.keys() - graph["ports"].keys():
        raise ValueError("incomplete instance coverage")
    roots = [names[p] for p, role in graph["nets"]["clk"].items() if role == "input"]
    return dict(d, deck="\n".join(lines) + "\n", annotation=stats, roots=roots)


def placed_circuit(trial):
    """Recreate the four-dot source from its local cells without reading the routed source SPEF."""
    graph = json.loads((trial / "graph.json").read_bytes())
    if graph["topology"] != "local_tx2":
        return design(trial)
    from surfing.compact_rc.deck import generated_controls
    from surfing.compact_rc.tile import circuit
    from surfing.wires.build import connectivity

    d = circuit(480, source=trial.with_name(graph["source_trial"]))
    if d["deck"] != (trial / "source.spice").read_text():
        raise ValueError("different local TX2 assembly")
    netlist = connectivity(d["deck"])
    if any(netlist[k] != graph[k] for k in ("cells", "ports", "nets", "branches")):
        raise ValueError("changed local TX2 terminal assignment")
    d["generated"] = generated_controls(trial, graph)
    return d, graph


def prepare(mode, period, trial=TRIAL):
    if mode not in MODES or period not in (*PERIODS, *EXTRA_PERIODS):
        raise ValueError("unknown study point")
    if mode == "tiny":
        return dot_design(trial, period, 70, (), nominal=True)
    from surfing.pre_rc.estimate import predict

    d, graph = placed_circuit(trial)
    if graph["profile"] != "tight" or d["name"] not in ("dot4", "tile"):
        raise ValueError("expected a tight dot or tile")
    d = stimulus(d, 6, period, 70)
    estimate = predict(trial) if mode == "placed" else predict(trial, model=None)
    d = layout(annotate(d, graph, estimate), "tight")
    prefix, _ = d["deck"].split(".control\n")
    step, stop = d["step_ps"], d["source"]["stop_ps"]
    probes = " ".join(f"v({pin})" for pin in d["roots"])
    d["deck"] = (
        prefix + f".save {probes}\n.control\nset num_threads=1\n.endc\n"
        f".tran {step}p {stop}p 0 {step}p\n.end\n"
    )
    d["annotation"].update(
        graph_sha256=digest(trial / "graph.json"),
        model=mode,
        placement_sha256=digest(trial / "placed.def"),
        lef_sha256=digest(trial / "cells.lef"),
        route=trial.name,
        profile="tight",
        instances=len(graph["cells"]),
        nets=len(graph["nets"]),
        cell_area_um2=graph["cell_area_um2"],
    )
    return d


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=MODES)
    parser.add_argument("period", type=int, choices=(*PERIODS, *EXTRA_PERIODS))
    parser.add_argument("--work", type=Path, default=WORK)
    parser.add_argument("--trial", type=Path, default=TRIAL)
    parser.add_argument("--measure-only", action="store_true")
    args = parser.parse_args()
    d = prepare(args.mode, args.period, args.trial)
    dest = args.work / f"{args.mode}{args.period}"
    if not args.measure_only:
        stage(d, dest)
        simulate(dest)
    r = measure(d, dest)
    path = dest / "results.json"
    if args.measure_only:
        if json.loads(path.read_bytes()) != json.loads(json.dumps(r)):
            raise ValueError("saved transient measurements differ")
    else:
        path.write_text(json.dumps(r, indent=2, allow_nan=False) + "\n")
    print(dest.name, r["verdict"], r["errors"], r["common_q_bands_ps"])


if __name__ == "__main__":
    main()
