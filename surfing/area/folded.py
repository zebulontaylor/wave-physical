"""Check the folded footprints, measured capture margins and equal-density launch periods."""

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.area.def_counts import BUILD, PHYSICAL, PREFIX, mixed, read
from surfing.area.estimate import HD, SITE
from surfing.area.fanout import load
from surfing.area.local import views
from surfing.area.powered import bank, coupled, geometry, groups, registered_trial, rounded
from surfing.factor_graph.tile import assemble
from surfing.registered_route.place import grid
from surfing.registered_route.run import boundary
from surfing.registered_route.tile import HD_ROWS


def recount():
    root = BUILD/"compact_route"
    return {key:mixed(root/key) for key in ("cut2_folded", "factor_folded_seed")}


def split_bank():
    original, parts = bank()
    counts = Counter(k for k, _ in boundary(True, split=True)[0].values())
    if Counter({PREFIX+k:n for k,n in counts.items()}) != original+Counter({PREFIX+"clkbuf_4":4}):
        raise ValueError("Expected four additional clock buffers")
    parts["clock"] = rounded(parts["clock"] + 4*SITE*HD["cells"]["clkbuf_4"]["sites"])
    sites, half, die = grid({"profile":"folded"}, HD_ROWS, tile=True)
    layout = dict(rows_um2=rounded(sites*(4*half+HD_ROWS)*SITE), die_um=[n/1000 for n in die])
    return counts, parts, layout


def dot_area(dot, widths):
    costs = {}
    for name, count in dot["counts"].items():
        if widths[name] != dot["widths"][name]:
            raise ValueError(f"Stale cell width for {name}")
        costs[name] = 2*SITE*count*widths[name]
    if rounded(sum(costs.values())) != dot["cell_area_um2"]:
        raise ValueError("Master area differs from the reported dot area")
    return groups(costs)


def comparison(refs, groups_um2, layout=None, period=None):
    """A measured period belongs only to the circuit that demonstrated it."""
    area = rounded(sum(groups_um2.values()))
    result = dict(occupied_um2=area, by_group_um2=groups_um2)
    if layout:
        result.update(geometry(layout))
    parity = {}
    for ref, control in refs.items():
        parity[ref] = {k:control[k+"_um2"]*control["period_ps"]/result[k+"_um2"]
                       for k in ("occupied", "rows", "die") if k+"_um2" in result}
    result["parity_period_ps"] = {k:{d:rounded(t) for d,t in row.items()} for k,row in parity.items()}
    if period:
        result["period_ps"] = period
        result["occupied_budget_um2"] = {k:rounded(v["product_um2_ps"]/period) for k,v in refs.items()}
        result["relative_density"] = {k:{d:rounded(t/period) for d,t in row.items()}
                                      for k,row in parity.items()}
    return result


def capture(name):
    trial = registered_trial(name)
    record = load(f"readout/{name}.json")
    output = record["output"]
    required = output["budget_ps"]["hold"]
    misses = [b["bit"] for b in output["bits"] if b["hold_ps"] < required]
    if (trial["route"] != "tile_reg" or trial["corner"] != "tt" or len(output["bits"]) != 40
            or round(min(b["hold_ps"] for b in output["bits"])-required, 3) != output["margin_ps"]["hold"]
            or (misses and trial["passed"])):
        raise ValueError(f"Invalid registered tile measurement in {name}")
    return dict(trial, hold_budget_ps=required, hold_misses=misses, margin_ps=output["margin_ps"],
                source_clocks=len(record["source"]["words"]), read_ps=output["read_ps"],
                launches=sum(c["launch"] is not None for c in output["capture"]))


def exclusions():
    root = PHYSICAL.parent/"wave-eda/surfing/transfer/routed"
    failed = {}
    for tag, source in (("tile650_neighbor", "tile650"), ("guide640_extremes", "guide640")):
        plan = read(root/f"{tag}_plan.json")
        result = read(root/f"{tag}_observed.json")
        base = load(f"compact_rc/evidence/{source}_coupled.json")
        if (result["verdict"] != "fail" or result["deck_sha256"] != plan["deck_sha256"]
                or plan["reference_sha256"] != base["samples_sha256"]):
            raise ValueError(f"Review changed stress evidence for {tag}")
        failed[tag] = dict(deck_sha256=result["deck_sha256"], worst_reset=result["worst_reset"])
    return failed


def extraction(dot, period):
    distributed = coupled(f"routed_tt{period}", dot, "folded_rc")
    flat = load(f"rc_crosscheck/tt{period}/folded_flat.json")
    meta = flat["annotation"]
    if (meta["view"] != "flat" or flat["source"]["period_ps"] != period
            or meta["graph_sha256"] != dot["sha256"]["graph.json"]
            or meta["reference_deck_sha256"] != distributed["deck_sha256"]):
        raise ValueError("Revisit folded flat extraction")
    common = []
    if distributed["verdict"] == flat["verdict"] == "pass":
        common = sorted(set(distributed["read_ps"]).intersection(flat["guarded_read_ps"]))
    return dict(distributed=distributed, flat_deck_sha256=flat["deck_sha256"],
                flat_verdict=flat["verdict"], flat_errors=flat["errors"], common_read_ps=common)


def nominal(dot):
    tile = assemble("folded")[2]
    if tile["counts"] != {k:4*n for k,n in dot["counts"].items()}:
        raise ValueError("The four-dot projection changed the master inventory")
    decks = {}
    for case, row in (("folded680", dot), ("foldedcarry", dot), ("foldedtile", tile)):
        trial = load(f"factor_graph/evidence/{case}.json")
        meta = trial["annotation"]
        if (meta["logic_graph_sha256"] != row["graph_sha256"] or not meta["ideal"]
                or meta["cell_area_um2"] != row["cell_area_um2"] or trial["verdict"] != "pass"
                or trial["source"]["period_ps"] != 680 or trial["corner"] != "tt"
                or 1790 not in trial["guarded_read_ps"]):
            raise ValueError(f"Nominal graph or timing mismatch for {case}")
        decks[case] = trial["deck_sha256"]
    return dict(period_ps=680, read_ps=1790, deck_sha256=decks, tile_graph_sha256=tile["graph_sha256"])


def report():
    base = load("area/powered.json")
    refs = base["controls"]
    actual = base["designs"]["registered"]
    trials = {name:capture(name) for name in ("registered-tile-640", "registered-tile")}
    if any(t["occupied_um2"] != actual["occupied_um2"] or geometry(t) != geometry(actual)
           for t in trials.values()):
        raise ValueError("Timing and occupied area refer to different layouts")
    passed = [t["period_ps"] for t in trials.values() if t["passed"]]
    registered = comparison(refs, actual["by_group_um2"], actual, min(passed, default=None))

    widths = views("cell_shrink/folded") | views("autocell/narrow")
    dot = load("compact_route/folded/dot4_folded.json")
    factor = load("factor_graph/candidates.json")["folded"]
    placement = load("area/folded_def.json")
    bank_counts, parts, planned = split_bank()
    dots, tiles = {}, {}
    for name, src in (("cut2_folded", dot), ("factor_folded", factor)):
        costs = dot_area(src, widths)
        layout = placement[name if name == "cut2_folded" else "factor_folded_seed"]
        scale = 4 if name == "cut2_folded" else 1
        if (layout["counts"] != {k:n*scale for k,n in src["counts"].items()}
                or layout["occupied_um2"] != rounded(scale*src["cell_area_um2"])):
            raise ValueError(f"Placed inventory changed for {name}")
        dots[name] = dict(geometry(dot if scale == 4 else layout), occupied_um2=src["cell_area_um2"],
                          by_group_um2=costs, relays=src["counts"]["sbuf"])
        tile = {k:rounded(v*4) for k,v in costs.items()}
        tiles[name] = comparison(refs, tile, layout if scale == 4 else None)
        tiles[name+"_split"] = comparison(refs, tile | parts, planned if scale == 4 else None)
    return dict(registered=registered, capture=trials, split_counts=bank_counts, dots=dots,
                tiles=tiles, excluded=exclusions(), nominal_factor=nominal(factor),
                folded_dot={str(t):extraction(dot, t) for t in (640,680)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recount", action="store_true", help="read the original DEF and LEF files")
    print(json.dumps(recount() if parser.parse_args().recount else report(), indent=2, sort_keys=True))
