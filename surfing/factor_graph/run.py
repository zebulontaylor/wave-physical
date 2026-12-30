"""Check each dual-rail pulse, adjacent words and a guarded ten-bit read."""

import argparse
import json
from pathlib import Path
import re

from surfing.compact_rc.deck import digest, layout
from surfing.compact_rc.dot import measure
from surfing.compact_wire.run import stimulus
from surfing.compact_route.route import AUTO, check_drawn, generated_controls
from surfing.extracted.check import gate_inputs
from surfing.extracted.network import annotate, pin_names
from surfing.extracted.run import simulate, stage
from surfing.factor_graph.circuit import VARIANTS, circuit
from surfing.factor_graph.tile import assemble
from surfing.grouping.compact import reapply
from surfing.tile.measure import expected
from surfing.tile.trace import edges, events, read_raw
from surfing.wires import build


def rebind_ladder(physical, planned, lef):
    """Allow only a ladder drive change with identical routed pin shapes."""
    old, new = physical["physical_kinds"], planned["physical_kinds"]
    if old.keys() != new.keys():
        raise ValueError("changed routed instances")
    narrow = (AUTO/"narrow.lef").read_text()
    replacements = {}
    for inst, kind in old.items():
        target = new[inst]
        if kind == target:
            continue
        if (not re.fullmatch(r"xb\d+_(neg|clk)\d+", inst) or not kind.startswith("inv_")
                or not target.startswith("inv_") or planned["cells"][inst][0] != "inv"
                or build.macro_text(lef, kind).replace(kind, "inv")
                != build.macro_text(narrow, target).replace(target, "inv")):
            raise ValueError(f"changed cell geometry or non-ladder instance at {inst}")
        replacements[inst] = [kind, target]
    if not replacements:
        raise ValueError("no ladder substitution")
    return replacements


def prepare(variant, period, *, carry=False, route=None, placed=False, read=None, offset=70,
            tile=False, rebind=False, repacked=False, edge_nm=None):
    # A repacked tile starts from a dot. Check its identity before mirroring.
    factory = assemble if tile and not repacked else circuit
    d, gr, inventory = factory(variant, carry=carry)
    if ((placed or rebind or repacked) and not route) or (placed and repacked):
        raise ValueError("choose one placement or routed layout")
    if edge_nm is not None and not repacked:
        raise ValueError("compaction requires a repacked placement")
    if route:
        physical = json.loads((route/"graph.json").read_text())
        if not repacked:
            build.check_source(route, require_route=not placed)
        if (digest(check_drawn(gr["profile"])) != physical["layout_sha256"]
                or digest(AUTO/"narrow.lef") != physical["support_sha256"]
                or digest(route/"source.spice") != physical["deck_sha256"]):
            raise ValueError("different physical source or cell abstract")
        keys = ("profile", "design", "control_profile", "dense_spice_sha256", "narrow_spice_sha256")
        if rebind:
            if generated_controls((route/"source.spice").read_text(), physical,
                                  physical["ladder"]) != physical["physical_kinds"]:
                raise ValueError("original sizing changed")
            changes = rebind_ladder(physical, gr, (route/"cells.lef").read_text())
        else:
            keys += ("topology", "physical_kinds", "ladder")
        for key in keys:
            if gr[key] != physical[key]:
                raise ValueError(f"different physical {key}")
        if physical["cell_area_um2"] != inventory["cell_area_um2"]:
            raise ValueError("different physical footprint")
        if gr["branches"] != physical["branches"]:
            d["deck"] = reapply(d["deck"], physical)
        elif any(gr[key] != physical[key] for key in ("cells", "ports", "nets")):
            raise ValueError("different connectivity")
        if repacked:
            from surfing.compact_route.repeat import replicate
            from surfing.factor_graph.physical import predict_layout, read_repacked
            from surfing.pack_rows.place import compact

            seed_hash = physical["source_placement_sha256"]
            placement = read_repacked(route, physical.copy())
            if edge_nm is not None:
                compact(placement, edge_nm)
            if tile:
                if rebind:
                    raise ValueError("replicate a dot with its original drive strengths")
                d, physical, inventory = assemble(variant, carry=carry, template=physical)
                placement = replicate(placement, physical, d["instances"])
            predicted, preview = predict_layout(placement, inventory["cell_area_um2"])
    d = stimulus(d, 6, period, offset)
    if read is not None:
        d["carry_read_ps"] = read
    if route:
        if placed or repacked:
            from surfing.estimated_wire.run import annotate as estimate
            from surfing.pre_rc.estimate import predict
            d = estimate(d, physical, predicted if repacked else predict(route))
        else:
            d = annotate(d, route, coupled=True)
        names = pin_names(physical)
        roots = [names[p] for p, role in physical["nets"]["clk"].items() if role == "input"]
        probes = roots
        if rebind:
            d["annotation"].update(substitutions=changes, source_variant=physical["topology"])
        d["annotation"].update(route=route.name, graph_sha256=digest(route/"graph.json"))
        if repacked:
            d["annotation"].update(commands_sha256=digest(route/"placement.tcl"),
                                   seed_sha256=seed_hash, preview=preview)
        else:
            d["annotation"]["placement_sha256"] = digest(route/"placed.def")
    else:
        roots = ["clk"]
        probes = [f"d{j}" for j in range(64 if tile else 32)]
        d["annotation"] = dict(ideal=True)
    d = layout(d, gr["profile"])
    model = "placement" if placed or repacked else "coupled" if route else "nominal"
    d["annotation"].update(variant=variant, cell_area_um2=inventory["cell_area_um2"], model=model,
                           logic_graph_sha256=inventory["graph_sha256"])
    prefix, _ = d["deck"].split(".control\n")
    step, stop = d["step_ps"], d["source"]["stop_ps"]
    save = " ".join(f"v({p})" for p in probes)
    deck = (prefix + f".save {save}\n.control\nset num_threads=1\n.endc\n"
            f".tran {step}p {stop}p 0 {step}p\n.end\n")
    return dict(d, roots=roots, deck=deck)


def separation(d, dest):
    """Compare successive input pulses at each gate, including same-tap connections."""
    g = d["graph"]
    t, v = read_raw(dest/"trace.raw", d["source"]["stop_ps"])
    threshold = d["supply_v"]/2
    traces = {k: edges(t, volts, threshold) for k, volts in v.items()}
    truth = [expected(g, word) for word in d["source"]["words"]]
    levels = [0]*len(g["inputs"]) + [n["level"] for n in g["nodes"]]
    groups = {"all": [], "same_tap": []}
    incomplete = []
    for node in g["nodes"]:
        i = node["id"]
        inputs = []
        for a, pair in gate_inputs(node):
            if d["annotation"].get("ideal"):
                pair = [f"t{a}", f"n{a}"]
            try:
                actual = events(pair, traces)
            except ValueError:
                break
            if [bit for _, _, bit in actual] != [row[a] for row in truth]:
                break
            inputs.append(actual)
        if len(inputs) != len(node["args"]):
            incomplete.append(i)
            continue
        aligned = any(levels[a] == levels[i] for a in node["args"])
        previous = None
        for j, wave in enumerate(zip(*inputs, strict=True)):
            first, last = zip(*((r, r+w) for r, w, _ in wave))
            overlap = min(last)-max(first)
            gap = min(first)-previous if previous is not None else None
            previous = max(last)
            groups["all"].append((i, j, overlap, gap))
            if aligned:
                groups["same_tap"].append((i, j, overlap, gap))
    result = dict(incomplete=incomplete)
    for key, rows in groups.items():
        if not rows:
            continue
        stat = dict(events=len(rows))
        for k, name in ((2, "overlap"), (3, "gap")):
            val, gate, word = min((r[k], r[0], r[1]) for r in rows if r[k] is not None)
            stat[name] = dict(ps=round(val, 3), gate=gate, word=word)
        result[key] = stat
    return result


def check(d, dest):
    result = measure(d, dest)
    margins = result["inputs_at_half_supply"] = separation(d, dest)
    if margins["incomplete"]:
        result["errors"]["race_check_incomplete"] = len(margins["incomplete"])
    elif min(margins["all"][key]["ps"] for key in ("overlap", "gap")) <= 0:
        result["errors"]["input_separation"] = 1
    if not result["guarded_read_ps"]:
        result["errors"]["guarded_read"] = 1
    if result["errors"]:
        result["verdict"] = "fail"
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("variant", choices=VARIANTS)
    p.add_argument("dest", type=Path)
    p.add_argument("--period", type=int, default=680)
    p.add_argument("--offset", type=int, default=70)
    p.add_argument("--read", type=int, help="require a fixed read at this delay and both ±20 ps offsets")
    p.add_argument("--route", type=Path)
    estimate = p.add_mutually_exclusive_group()
    estimate.add_argument("--placed", action="store_true", help="estimate RC from the placed DEF")
    estimate.add_argument("--repacked", action="store_true", help="estimate RC from the placement Tcl")
    p.add_argument("--edge-nm", type=int, help="compact a repacked dot into this square before estimation")
    p.add_argument("--carry", action="store_true")
    p.add_argument("--tile", action="store_true")
    p.add_argument("--measure-only", action="store_true")
    p.add_argument("--rebind", action="store_true", help="reuse wires for pin-identical ladder sizes")
    a = p.parse_args()
    if (a.placed or a.repacked or a.rebind) and not a.route:
        p.error("specify --route for a placement estimate or drive substitution")
    if a.read is not None and (a.read <= 20 or a.read % 10):
        p.error("read must be a positive 10 ps grid point with room for the guard")
    d = prepare(a.variant, a.period, carry=a.carry, route=a.route, placed=a.placed,
                read=a.read, offset=a.offset, tile=a.tile, rebind=a.rebind, repacked=a.repacked,
                edge_nm=a.edge_nm)
    if not a.measure_only:
        stage(d, a.dest)
        simulate(a.dest)
    result = check(d, a.dest)
    print(result["verdict"], result["errors"], result["guarded_read_ps"],
          result["common_q_bands_ps"], result["inputs_at_half_supply"])
    out = a.dest/"results.json"
    if a.measure_only and out.exists() and json.loads(out.read_text()) != json.loads(json.dumps(result)):
        raise ValueError("measurements changed")
    out.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n")
    return int(result["verdict"] != "pass")


if __name__ == "__main__":
    raise SystemExit(main())
