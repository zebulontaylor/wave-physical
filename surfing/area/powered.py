"""Compare occupied cells, row area and die area at four results per launch."""

from collections import Counter
import json
from math import ceil
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.area.def_counts import PREFIX
from surfing.area.estimate import HD, SITE
from surfing.area.fanout import load
from surfing.area.interface import LATCH_SITES
from surfing.area.local import controls, report as local
from surfing.registered_route.run import boundary

PERIODS = (600, 630, 640, 650, 680)


def rounded(value):
    return round(value, 4)


def geometry(row):
    x, y = row["die_um"]
    return dict(rows_um2=row.get("placed_core_area_um2", row.get("rows_um2")),
                die_um=row["die_um"], die_um2=rounded(x*y))


def reference(name, timing, record):
    route = load(f"../pareto/route/{name}.json")
    if (record["rows_um2"] != route["row_area_um2"] or
            any(route["sha256"][k] != v for k,v in record["sha256"].items())):
        raise ValueError(f"Unmatched reference DEF for {name}")
    parts = Counter()
    for master, n in record["counts"].items():
        kind = next((k for k in ("fill", "tap", "diode") if master.startswith(k)), "functional")
        parts[kind] += n*record["sites"][master]
    areas = {k:rounded(SITE*v) for k,v in parts.items()}
    occupied = rounded(areas["functional"] + areas["diode"])
    if rounded(sum(areas.values())) != record["rows_um2"] or round(occupied) != timing["area_um2"]:
        raise ValueError("Routed DEF and OpenROAD design area disagree")
    product = occupied*timing["period_ps"]
    return geometry(record) | dict(occupied_um2=occupied, reported_um2=timing["area_um2"],
                                   components_um2=areas, period_ps=timing["period_ps"],
                                   product_um2_ps=rounded(product), area_budget_um2={
                                       str(t):rounded(product/t) for t in PERIODS})


def groups(costs):
    totals = Counter()
    for cell, area in costs.items():
        if cell in ("smaj", "sxor3", "sand", "sxor"):
            name = "arithmetic"
        elif cell == "sbuf":
            name = "relays"
        elif cell.startswith("pad"):
            name = "pads"
        elif cell in ("surf_tx2", "surf_rx"):
            name = "interface"
        else:
            name = "timing"
        totals[name] += area
    return {k:rounded(v) for k,v in totals.items()}


def bank():
    cells, _ = boundary(True)
    sizes = {k:v["sites"] for k,v in HD["cells"].items()} | {"dlxtn_1":LATCH_SITES}
    totals = Counter()
    for inst, (kind, _) in cells.items():
        if inst.startswith(("xinv","xboost")):
            group = "input_drivers"
        elif kind in ("dlxtn_1", "dfxtp_1"):
            group = "storage"
        else:
            group = "clock"
        totals[group] += sizes[kind]
    return Counter(PREFIX+k for k,_ in cells.values()), {k:rounded(SITE*v) for k,v in totals.items()}


def design(refs, parts, source=None):
    area = rounded(sum(parts.values()))
    result = dict(occupied_um2=area, by_group_um2=parts,
                  parity_period_ps={k:rounded(r["product_um2_ps"]/area) for k,r in refs.items()},
                  excess_um2={k:{t:rounded(area-a) for t,a in r["area_budget_um2"].items()}
                              for k,r in refs.items()})
    if source:
        result.update(geometry(source))
        for dim in ("rows", "die"):
            size = dim+"_um2"
            result[dim+"_parity_period_ps"] = {
                k:rounded(r[size]*r["period_ps"]/result[size]) for k,r in refs.items()}
    return result


def coupled(name, route, source="compact_rc"):
    result = load(f"{source}/evidence/{name}.json")
    if (result["annotation"]["spef_sha256"] != route["sha256"]["routed.spef"]
            or result["corner"] != "tt" or not result["annotation"]["coupled"]):
        raise ValueError(f"Timing case {name} uses a different route or condition")
    return dict(period_ps=result["source"]["period_ps"], words=len(result["source"]["words"]),
                read_ps=result["guarded_read_ps"], verdict=result["verdict"], errors=result["errors"],
                deck_sha256=result["deck_sha256"], spef_sha256=result["annotation"]["spef_sha256"])


def registered_trial(name):
    """Keep the HD bank, generated cells and measured parasitics tied to one route."""
    result = load(f"readout/{name}.json")
    meta = result["annotation"]
    record = load(f"registered_route/{meta['route']}.json")
    route = record["route"]
    hd = {k.removeprefix(PREFIX):n for k,n in route["counts"].items() if k.startswith(PREFIX)}
    if (not route["routed"] or route["router_violations"] or not meta["coupled"]
            or meta["spef_sha256"] != route["sha256"]["routed.spef"]
            or meta["graph_sha256"] != route["sha256"]["graph.json"]
            or meta["hd_cells"] != hd or meta["cell_area_um2"] != route["cell_area_um2"]
            or record["hd_lef_sha256"] != HD["sha256"]["sky130hd_std_cell.lef"]):
        raise ValueError(f"Unmatched registered measurement {name}")
    return dict(geometry(record["layout"]), occupied_um2=meta["cell_area_um2"],
                period_ps=result["source"]["period_ps"], corner=result["corner"],
                passed=result["passed"], errors=result["errors"], deck_sha256=result["deck_sha256"],
                spef_sha256=meta["spef_sha256"], route=meta["route"])


def registered_route(placed):
    record = load("registered_route/tile_reg.json")
    route, layout = record["route"], record["layout"]
    hashes = route["sha256"]
    if (not route["routed"] or route["router_violations"] or route["counts"] != placed["counts"]
            or route["cell_area_um2"] != placed["occupied_um2"] or geometry(layout) != geometry(placed)
            or record["hd_lef_sha256"] != HD["sha256"]["sky130hd_std_cell.lef"]
            or hashes["placed.def"] != placed["def_sha256"] or hashes["cells.lef"] != placed["lef_sha256"]
            or hashes["graph.json"] != placed["graph_sha256"]):
        raise ValueError("Registered placement or masters changed in routing")
    return dict(physical_cells=route["physical_cells"], loaded_nets=route["routed_nets"],
                sink_pins=route["sink_pins"], spef_sha256=hashes["routed.spef"],
                routed_def_sha256=hashes["routed.def"])


def targets(counts, widths, registered):
    """Quantify changes in isolation, holding control and boundary costs constant."""
    arithmetic = sum(counts[k] for k in ("sand", "smaj", "sxor", "sxor3"))
    pairs = counts["smaj"]
    if counts["sxor3"] != pairs:
        raise ValueError("Expected one parity gate per majority")
    required = {}
    for period, excess in registered["excess_um2"]["pipe8"].items():
        # Use integer ten-thousandths of a square micrometre at the site boundary.
        sites = max(0, ceil(round(excess*10000)/round(2*SITE*10000)))
        required[period] = dict(double_sites=sites, relays=ceil(sites/widths["sbuf"]),
                                max_full_adder_sites=widths["smaj"]+widths["sxor3"]-ceil(sites/pairs))
    return dict(arithmetic_count=arithmetic, one_site_per_arithmetic_um2=rounded(arithmetic*2*SITE),
                relay_count=counts["sbuf"], full_adders=pairs, pipe8=required)


def projection(option, route, parts, refs):
    """Scale only dot masters, charging the shared HD boundary once."""
    counts = option["counts"]
    if any(route["widths"][k] != option["widths"][k] for k in counts):
        raise ValueError("Different master geometry for the dot projection")
    costs = groups({k:4*n*route["widths"][k]*2*SITE for k,n in counts.items()})
    if (rounded(sum(costs.values())) != rounded(4*option["cell_area_um2"])
            or 4*counts["surf_rx"] != 40 or 4*counts["surf_tx2"] != 128):
        raise ValueError("Unmatched replicated boundary")
    area = rounded(sum(costs.values())+sum(parts.values()))
    return dict(occupied_um2=area, by_group_um2=costs | parts,
                parity_period_ps={k:rounded(r["product_um2_ps"]/area) for k,r in refs.items()})


def candidates(held, parts, refs):
    guard = load("factor_graph/candidates.json")["guard"]
    decks = {}
    for case in ("guard680", "guardcarry"):
        check = load(f"factor_graph/evidence/{case}.json")
        meta = check["annotation"]
        if (meta["logic_graph_sha256"] != guard["graph_sha256"] or not meta["ideal"]
                or meta["cell_area_um2"] != guard["cell_area_um2"] or check["verdict"] != "pass"):
            raise ValueError(f"Stale nominal dot test for {case}")
        decks[case] = check["deck_sha256"]
    padfree = load("padfree/dot4_padfree.json")
    if {k:n for k,n in held["counts"].items() if not k.startswith("pad")} != {
            k:4*n for k,n in padfree["counts"].items()}:
        raise ValueError("Removing pads also changed active cells")
    return dict(guard=dict(projection(guard, held, parts, refs), graph_sha256=guard["graph_sha256"],
                           nominal_dot_deck_sha256=decks),
                padfree=dict(projection(padfree, held, parts, refs),
                             routed_dot=coupled("routed_tt640", padfree, "padfree")))


def report():
    records = load("area/pipeline_def.json")
    refs = {k:reference(k, run, records[k]) for k,run in controls().items()}
    held = load("compact_route/cut2_tx2.json")
    guided = load("compact_repairs/cut2_guide.json")
    if (held["sha256"]["placed.def"] != guided["sha256"]["placed.def"]
            or held["counts"] != guided["counts"] or held["cell_area_um2"] != guided["cell_area_um2"]):
        raise ValueError("Guide repair changed placement or cells")
    core = groups(local()["occupied_um2"])
    extra, parts = bank()
    costs = load("area/dense.json")["designs"]["cut2_inset"]["area_um2"]
    common = core | dict(storage=costs["flops"], clock=costs["clock"])
    placed = load("area/registered_def.json")
    designs = dict(held=design(refs, core, held), common=design(refs, common),
                   registered=design(refs, core | parts, placed))
    if (held["cell_area_um2"] != designs["held"]["occupied_um2"]
            or placed["counts"] != Counter(held["counts"])+extra
            or placed["occupied_um2"] != designs["registered"]["occupied_um2"]):
        raise ValueError("Core and group costs differ")
    observations = {f"tile{t}_coupled":coupled(f"tile{t}_coupled", held) for t in (640, 650, 680)}
    observations["tile680_heldout"] = coupled("tile680_heldout", held)
    observations["guide640_coupled"] = coupled("guide640_coupled", guided)
    return dict(designs=designs, controls=refs, held_measurements=observations,
                registered_measurements={"dot4":registered_trial("registered-dot")},
                targets=targets(held["counts"], held["widths"], designs["registered"]),
                projections=candidates(held, parts, refs),
                registered_counts=extra, registered_status="routed",
                registered_route=registered_route(placed))


if __name__ == "__main__":
    print(json.dumps(report(), indent=2, sort_keys=True))
