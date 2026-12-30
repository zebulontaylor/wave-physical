"""Check occupied area and equal-density periods for the four local TX2 dots."""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.area.estimate import HD, SITE, SURF, digest
from surfing.area.fanout import load
from surfing.area.interface import LATCH_SITES
from surfing.area.routes import sites


def controls():
    result = {}
    for name, tag, period in (("pipe2d", "floor", 2385), ("pipe8", "edge", 1360)):
        row = load(f"../pareto/route/{name}.json")
        run = load(f"../pareto/gate/results/pareto_{name}_{tag}.json")
        case = run["cases"][f"tt_{period}"]
        if (row["area_um2"] != run["area_um2"] or row["bits"][:2] != [64, 40]
                or row["sha256"]["trial.json"] != run["trial_sha256"] or case["period_ps"] != period
                or not case["passed"] or case["matched_words"] != 10000
                or any(row["sha256"][k] != run["route_sha256"][k] for k in ("routed.spef", "routed.v"))):
            raise ValueError(f"Unmatched gate measurement for {name}")
        product = period*row["area_um2"]
        result[name] = dict(area_um2=row["area_um2"], period_ps=period, product_um2_ps=product,
                            area_budget_um2={str(t):round(product/t, 4) for t in (600, 630, 640)},
                            spef_sha256=row["sha256"]["routed.spef"])
    return result


def views(source):
    report = load(f"{source}.json")
    path = SURF/source
    widths = sites(path.with_suffix(".lef"), 5.44)
    if not {digest(path.with_suffix(ext)) for ext in (".lef", ".spice")} <= set(report["sha256"].values()):
        raise ValueError(f"Stale cell views for {source}")
    for name, cell in report["cells"].items():
        if (round(2*SITE*widths[name], 4) != cell["area_um2"] or not cell["mos_graph_match"]
                or not cell["gds_roundtrip_match"] or cell["drc_errors"] or cell["access_drc_errors"]):
            raise ValueError(f"Unverified footprint for {name}")
    return widths


def report():
    refs = controls()
    tile = load("compact_route/cut2_tx2.json")
    dot = load("compact_route/dot4_tight.json")
    inset = load("compact_route/dot4_inset.json")
    widths = views("autocell/tight") | views("autocell/narrow")
    counts = tile["counts"]
    if (counts != {k:4*n for k,n in dot["counts"].items()}
            or dot["sha256"]["routed.spef"] != tile["seed_spef_sha256"]
            or tile["dense_spice_sha256"] != digest(SURF/"autocell/tight.spice")
            or tile["narrow_spice_sha256"] != digest(SURF/"autocell/narrow.spice")
            or tile["placed_core_area_um2"] != round(tile["rows"]*tile["sites_per_row"]*2*SITE, 4)
            or tile["nets"]["input"] != 64 or tile["nets"]["output"] != 40
            or not tile["routed"] or tile["router_violations"]):
        raise ValueError("Expected four routed copies with shared inputs")
    occupied = {}
    for master, n in counts.items():
        width = int(master[3:]) if master.startswith("pad") else widths[master]
        if width != tile["widths"][master]:
            raise ValueError(f"Wrong LEF width for {master}")
        occupied[master] = round(n*width*2*SITE, 4)
    area = round(sum(occupied.values()), 4)
    if area != tile["cell_area_um2"] or area != 4*dot["cell_area_um2"]:
        raise ValueError("Cell count and routed footprint disagree")

    dot_results = {}
    for case, route in (("dot630_step2", inset), ("tight600_coupled", dot)):
        measured = load(f"compact_rc/evidence/{case}.json")
        if (measured["annotation"]["spef_sha256"] != route["sha256"]["routed.spef"]
                or measured["verdict"] != "pass" or measured["corner"] != "tt"):
            raise ValueError(f"Unmatched coupled dot for {case}")
        dot_results[case] = dict(held_um2=route["cell_area_um2"], period_ps=measured["source"]["period_ps"],
                                 deck_sha256=measured["deck_sha256"])

    sizes = {k:v["sites"] for k,v in HD["cells"].items()} | {"dlxtn_1":LATCH_SITES}
    repaired = load("readout/tight.json")
    boundary = repaired["boundary"]
    added = {k:round(SITE*sizes[k]*n, 4) for k,n in boundary["counts"].items()}
    if (repaired["failures"] or repaired["annotation"]["spef_sha256"] != dot["sha256"]["routed.spef"]
            or added != boundary["added_um2"] or boundary["counts"]["dfxtp_1"] != 10
            or any(boundary["counts"][k] != 32 for k in ("dlxtn_1", "clkinv_2", "bufinv_16"))
            or round(area/4+sum(added.values()), 4) != boundary["total_um2"]):
        raise ValueError("Stale dot launch and capture budget")
    reserve = load("area/results.json")["registered_tile"]["boundary_clock"]["area_um2"]
    # The tile joins pairs at its input ports. Sharing only the latch
    # and predriver keeps two output stages but requires split input nets.
    shared = 64*SITE*(LATCH_SITES+sizes["clkinv_2"])
    output = 64*SITE*sizes["bufinv_16"]
    stronger = 64*SITE*(sizes["clkinv_4"]-sizes["clkinv_2"])
    manual = views("dense/inset")
    if load("dense/inset.json")["schematic_sha256"] != load("autocell/tight.json")["schematic_sha256"]:
        raise ValueError("Arithmetic library changed")
    saved = {k:round((widths[k]-n)*counts[k]*2*SITE, 4) for k,n in manual.items() if widths[k] > n}
    projected = area + 4*sum(added.values()) + reserve
    options = dict(held=area, common=area+104*SITE*sizes["dfxtp_1"]+reserve,
                   replicated=projected, shared_input=projected-shared-output+stronger,
                   shared_mixed=projected-shared-output+stronger-sum(saved.values()),
                   two_drivers=projected-shared, two_drivers_mixed=projected-shared-sum(saved.values()))
    budgets = {k:dict(area_um2=round(a, 4),
                      parity_period_ps={r:round(v["product_um2_ps"]/a, 4) for r,v in refs.items()})
               for k,a in options.items()}
    coupled = load("compact_rc/evidence/tile640_coupled.json")
    if coupled["annotation"]["spef_sha256"] != tile["sha256"]["routed.spef"]:
        raise ValueError("Unmatched four-dot SPEF")
    return dict(controls=refs, single_dot=dot_results, occupied_um2=occupied,
                held_tile_640ps={k:coupled[k] for k in ("deck_sha256", "verdict", "errors")},
                tile_spef_sha256=tile["sha256"]["routed.spef"], row_um2=tile["placed_core_area_um2"],
                boundary_per_dot_um2=added, boundary_deck_sha256=repaired["deck_sha256"],
                clock_reserve_um2=reserve, narrower_masters_save_um2=saved, budgets=budgets)


if __name__ == "__main__":
    print(json.dumps(report(), indent=2, sort_keys=True))
