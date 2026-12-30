"""Recount the shared, fused and pruned 2×2 decks with one boundary budget."""

from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.area.estimate import HERE, PHYSICAL, digest, estimate
from surfing.area.fanout import drawings, load, physical
from surfing.compact.design import circuit
from surfing.optimized import run

MATH = {"sand", "sxor", "smaj", "sxor3"}
RELAYS = {"sbuf", "psbuf"}
OUT = PHYSICAL/"build/surfing/area"


def controls():
    plans = {}
    for name, period in (("pipe6", 1400), ("pipe2d", 2400)):
        route = load(f"../pareto/route/{name}.json")
        sim = load(f"../pareto/gate/results/pareto_{name}_tt.json")
        trial = sim["cases"][f"tt_{period}"]
        if (not trial["passed"] or trial["matched_words"] != 10000
                or route["area_um2"] != sim["area_um2"] or route["bits"][:2] != [64, 40]
                or any(sim["route_sha256"][k] != route["sha256"][k] for k in ("routed.v", "routed.spef"))):
            raise ValueError(f"Unmatched route and TT schedule for {name}")
        area = route["area_um2"]
        plans[name] = dict(period_ps=period, prefill_um2=area, cycles=route["cycles"],
                           parity_at_480ps_um2=round(area*period/480, 6),
                           routed_v_sha256=route["sha256"]["routed.v"])
    return plans


def budget(groups, pad, flops, clock, targets):
    def portion(names):
        return round(sum(g["area_um2"] for k,g in groups.items() if k in names), 6)

    timing = groups.keys()-MATH-RELAYS-{"surf_tx4", "surf_rx"}
    split = dict(arithmetic=portion(MATH), relays=portion(RELAYS), timing=portion(timing),
                 interface=portion({"surf_tx4", "surf_rx"}), pads=pad, flops=flops, clock=clock)
    total = round(sum(split.values()), 6)
    return dict(area_um2=split, prefill_um2=total, deck_um2=round(total-flops-clock, 6),
                parity_period_ps={k:round(v["period_ps"]*v["prefill_um2"]/total, 4)
                                  for k,v in targets.items()})


def netlist(kind, period):
    if kind == "fanout":
        d = run.circuit("tile", "fanout", period=period, taper=True, wn=1.15)
    else:
        d = circuit(kind, period)
    logical = run.graph_hash(d["graph"])
    if kind == "pruned_psbuf":
        # Keep the hash of the logic proof and check every physical relay separately.
        d["graph"]["nodes"] = [dict(n, op="psbuf") if n["op"] == "sbuf" else n
                               for n in d["graph"]["nodes"]]
    return d, logical


def recount(kind, refs, sizes, cells, targets):
    d, graph_hash = netlist(kind, 480)
    row = estimate("tile", refs, sizes, kind, d)
    groups = {k:{key:g[key] for key in ("instances", "area_um2", "transistor_count", "gate_width_um")}
              for k,g in row["by_group"].items()}
    plan = budget(groups, row["pad_um2"], row["boundary_flops"]["area_um2"],
                  row["boundary_clock"]["area_um2"], targets)
    if row["prefill_um2"] != plan["prefill_um2"] or row["deck_um2"] != plan["deck_um2"]:
        raise ValueError("Cannot reconcile full deck")
    sources = row["source_sha256"]
    decks = {"tt_480ps":sources.pop("run.sp")}
    if kind == "fused":
        slow, _ = netlist(kind, 720)
        def parts(text):
            return [x for x in text.splitlines() if x.startswith(("X", "R", "C", ".include"))]
        if parts(slow["deck"]) != parts(d["deck"]):
            raise ValueError("Different circuits across fused rates")
        decks["tt_720ps"] = sha256(slow["deck"].encode()).hexdigest()
    if kind == "fanout":
        timed = load("optimized/rates/fanout_tt_tile_taper_wn1.15_480ps.json")
        if timed["deck_sha256"] != decks["tt_480ps"] or timed["graph_sha256"] != graph_hash:
            raise ValueError("480 ps reference and counted graph differ")
    return plan | dict(by_group=groups, data_gates=row["data_gates"], data_rails=row["data_rails"],
                       levels=row["levels"], transistor_count=row["transistor_count"],
                       gate_width_um=row["gate_width_um"], pad_loads=row["pads"]["tree_pad"]["loads"],
                       pad_ff=row["pads"]["tree_pad"]["target_ff"],
                       drawn_fingers=physical(row, cells, {"sxor3":"sxor3_keep"}),
                       graph_sha256=graph_hash, connected_decks_sha256=decks, source_sha256=sources)


def report():
    sizes, cells, files = drawings()
    sizes["sxor3"] = sizes["sxor3_keep"]
    refs = load("area/results.json")["references"]
    targets = controls()
    names = ("fanout", "fused", "pruned", "pruned_psbuf")
    return dict(designs={k:recount(k, refs, sizes, cells, targets) for k in names},
                controls=targets, layout_sha256=files, script_sha256=digest(Path(__file__)))


def write(name, report):
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT/name).write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")
    for key, row in report["designs"].items():
        print(key, row["transistor_count"], "MOS,", row["prefill_um2"], "um^2")


if __name__ == "__main__":
    write("compact.json", report())
