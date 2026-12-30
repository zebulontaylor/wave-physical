"""Link the 15-tap fanout decks to the drawn cells, including split fingers."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.area.estimate import DUAL, PHYSICAL, SURF, digest, estimate, footprints
from surfing.layout import compare
from surfing.optimized.run import circuit, graph_hash
from surfing.tile.run import GROUPED_PS, variant

LAYOUT = SURF/"layout"
# Different inverter widths can share a LEF rectangle. Keep their electrical
# views distinct when comparing the drawn devices with each connected deck.
ALIASES = {
    "spine_inv_wn0.7": ("inv", "inv_070"), "spine_inv_wn0.8": ("inv", "inv_080"),
    "spine_inv_wn0.95": ("inv", "inv"), "spine_inv_wn1.15": ("inv_115", "inv_115"),
    "tree_inv_wn2.3": ("tree_inv", "inv_230"), "tree_inv_wn2.4": ("tree_inv", "tree_inv"),
}
MACROS = {"cells": sorted(DUAL), "support": ["inv", "tree_inv", "surf_tx", "surf_rx", "surf_tap"],
          "alternate": ["surf_tx2", "surf_tx4", "sxor3"], "keeper": ["sxor3_keep"],
          "relay": ["psbuf"], "taper": ["inv_115"], "sense": ["surf_rx_sense"],
          "sense2": ["surf_rx_sense2"]}


def load(path):
    return json.loads((SURF/path).read_text())


def drawings():
    saved = load("layout/results.json")
    for key, stamp in saved["sources_sha256"].items():
        if key.endswith(".spice") and digest(SURF/key) != stamp:
            raise ValueError(f"Source changed since extraction of {key}")
    if digest(SURF/"pseudo/relay.spice") != load("layout/relay.json")["source_sha256"]:
        raise ValueError("Relay has changed since extraction")
    cells, sizes, files = {}, {}, {}
    for stem, names in MACROS.items():
        info = load(f"layout/{stem}.json") if stem in ("relay", "taper") else saved
        layout = footprints(LAYOUT/f"{stem}.lef", {n:n for n in names})
        sizes.update(layout)
        cells.update(info["cells"])
        view = {"cells": "rails", "alternate": "fanout"}.get(stem, stem)
        for key in (f"{stem}.lef", f"{view}.spice"):
            files[key] = digest(LAYOUT/key)
            if files[key] != info.get("views_sha256", info.get("sha256"))[key]:
                raise ValueError(f"Stale drawing {key}")
    for name, (macro, _) in ALIASES.items():
        sizes[name] = sizes[macro]
    for name, shape in sizes.items():
        cell = cells[ALIASES.get(name, (name, name))[1]]
        if (cell["drc_errors"] or not cell["mos_graph_match"] or not cell["gds_roundtrip_match"]
                or any(cell[k] != shape[k] for k in ("area_um2", "width_um", "height_um"))):
            raise ValueError(f"Invalid layout for {name}")
    return sizes, cells, files


def physical(row, cells, renamed=None):
    fingers = 0
    for key, group in row["by_group"].items():
        cell = (renamed or {}).get(key, ALIASES.get(key, (key, key))[1])
        count = group["instances"]
        if (not group["measured_footprint"] or
                group["area_um2"] != round(count*cells[cell]["area_um2"], 6)):
            raise ValueError(f"Missing footprint for {key}")
        fingers += count*cells[cell]["drawn_fets"]
    return fingers


def periods():
    """Only the standalone loaded timing chains have these archived deck hashes."""
    rows = {}
    for stem in ("widths", "cadence", "fanout_ss_2450_1_15"):
        source = load(f"pulses/{stem}.json")
        for key in ("and.spice", "pulses/chain.spice", "pulses/chain.py", "pulses/sizing.py"):
            if digest(SURF/key) != source["source_sha256"][key]:
                raise ValueError(f"Timing chain changed in {key}")
        for corner, run in source["fanout"]["1.15"].items():
            if run["depth"] != 15 or run["wn_um"] != 1.15:
                raise ValueError("Expected 15 taps at 1.15 µm")
            rows[f"{corner}_{run['period_ps']}ps"] = dict(
                corner=corner, period_ps=run["period_ps"], timing_deck_sha256=run["deck_sha256"])
    return rows


def connected(name, decks, refs, sizes, cells):
    hashes = {}
    network = None
    for d in decks:
        key = f"{d['corner']}_{d['source']['period_ps']}ps"
        if not d["tapered"] or d["wn"] != 1.15:
            raise ValueError("Expected the tapered chain at 1.15 µm")
        components = [line for line in d["deck"].splitlines()
                      if line.startswith(("X", "C", "R", ".include"))]
        if network is not None and components != network:
            raise ValueError(f"Devices, wiring or loads differ at {key}")
        network = components
        hashes[key] = sha256(d["deck"].encode()).hexdigest()
        if len(hashes) == 1:
            anchor = d
    row = estimate(name, refs, sizes, candidate=anchor)
    source = row["source_sha256"].copy()
    if source.pop("run.sp") != next(iter(hashes.values())):
        raise ValueError("Anchor deck mismatch")
    keep = ("levels", "data_gates", "data_rails", "input_bits", "output_bits", "transistor_count",
            "gate_width_um", "data_layout_um2", "drawn_cells_um2", "pad_um2", "deck_um2",
            "prefill_um2", "vs_reference_x", "pads")
    return {k:row[k] for k in keep} | dict(
        drawn_fingers=physical(row, cells), graph_sha256=graph_hash(anchor["graph"]),
        counts={k:g["instances"] for k, g in row["by_group"].items()},
        flop_um2=row["boundary_flops"]["area_um2"], clock_um2=row["boundary_clock"]["area_um2"],
        source_sha256=source, connected_decks_sha256=hashes)


def alternate(name, kind, refs, sizes, cells, original):
    """Price one replacement on its own graph and timing chain."""
    if kind == "keeper":
        d = circuit(name, "fused", keeper=True)
        old, new = "sxor3", "sxor3_keep"
        sizes = sizes | {old:sizes[new]}
        rename = {old:new}
    else:
        from surfing.pseudo.fanout import circuit as relay

        d = relay(name, "psbuf")
        old, new = "sbuf", "psbuf"
        rename = {}
    if graph_hash(d["graph"]) != original["graph_sha256"]:
        raise ValueError("Graph changed")
    if kind == "relay":
        # The logic checker keeps the old operation name for this substitution.
        d["graph"]["nodes"] = [dict(n, op=new) if n["op"] == old else n for n in d["graph"]["nodes"]]
    row = estimate(name, refs, sizes, kind, d)
    n = original["counts"][old]
    delta = round(n*(cells[new]["area_um2"]-cells[old]["area_um2"]), 6)
    if row["prefill_um2"] != round(original["prefill_um2"]+delta, 6):
        raise ValueError("Area change extends beyond the replacement")
    return dict(replacements=n, delta_um2=delta, drawn_fingers=physical(row, cells, rename),
                schematic_mos=row["transistor_count"], gate_width_um=row["gate_width_um"],
                prefill_um2=row["prefill_um2"], deck_sha256=row["source_sha256"]["run.sp"])


def receivers(cells):
    rows = {}
    for name in ("surf_rx", "surf_rx_sense", "surf_rx_sense2"):
        _, devices = compare.reference(name, name, {})
        widths = [sum(w for model, _, w, _ in devices if model.endswith(kind+"fet_01v8"))
                  for kind in ("n", "p")]
        rows[name] = dict(mos=len(devices), area_um2=cells[name]["area_um2"],
                          n_width_um=float(widths[0]), p_width_um=float(widths[1]))
    return rows


def route_changes(cells):
    """Reprice the drive experiments on the archived spines route."""
    drive = load("drive/results.json")["routes"]["spines"]
    tree = load("tree/spines_boost65_layout.json")
    if any(drive["sha256"][k] != tree["sha256"][k] for k in ("graph.json", "routed.spef")):
        raise ValueError("Different routes")
    sized = load("drive/layout.json")
    if sized["lef_sha256"] != digest(SURF/"drive/sized.lef"):
        raise ValueError("Stale driver LEF")
    logic = Counter({k:v for k,v in drive["counts"].items() if not k.endswith("_x1")})
    boost = tree["route_stats"]["boost"]
    timing = Counter(("surf_tap" if net.startswith("b") else "tree_inv")+f"_{n}x"
                     for net,n in boost["gains"].items())
    rows = dict(route_sha256=drive["sha256"], data_gates=drive["gates"])
    for key, count, lef, expected in (
            ("data", logic, SURF/"drive/sized.lef", drive["added_logic_um2"]),
            ("timing", timing, LAYOUT/"boost.lef", boost["area_um2"])):
        new = footprints(lef, {n:n for n in count})
        views = cells | sized["cells"]
        if any(views[k]["drc_errors"] or views[k]["area_um2"] != new[k]["area_um2"] for k in count):
            raise ValueError(f"Invalid drawing for {key}")
        delta = sum(n*(new[k]["area_um2"]-cells[k.rsplit("_", 1)[0]]["area_um2"])
                    for k,n in count.items())
        if round(delta, 6) != expected:
            raise ValueError(f"Incorrect delta for {key}")
        rows[key] = dict(changed=sum(count.values()), replacements=count, delta_um2=round(delta, 6))
    plan = load("drive/tx_plan.json")
    for key, filename in (("graph", "graph.json"), ("spef", "routed.spef"), ("rc", "rc.json")):
        if plan[f"{key}_sha256"] != drive["sha256"][filename]:
            raise ValueError("TX plan belongs to another route")
    tx = load("drive/tx_layout.json")
    lef = SURF/"drive/tx.lef"
    area = footprints(lef, {"tx":"surf_tx_drive"})["tx"]["area_um2"]
    if tx["drc_errors"] or digest(lef) != tx["sha256"]["tx.lef"] or tx["area_um2"] != area:
        raise ValueError("Invalid TX drawing")
    n = len(plan["tx_drive_ff"])
    rows["transmitter"] = dict(changed=n, delta_um2=round(n*(area-cells["surf_tx"]["area_um2"]), 6))
    return rows


def report():
    sizes, cells, views = drawings()
    refs = load("area/results.json")["references"]
    variants = load("area/variants.json")["variants"]
    rates = periods()
    rows = {}
    for name in ("dot4", "tile"):
        decks = (circuit(name, "fanout", corner=r["corner"], period=r["period_ps"],
                         taper=True, wn=1.15) for r in rates.values())
        rows[name] = connected(name, decks, refs, sizes, cells)
    grouped = (variant("tile", "grouped", corner=c) for c in GROUPED_PS)
    controls = connected("tile", grouped, refs, sizes, cells)
    changes = {}
    for key, graph in (("keeper", "fused"), ("relay", "fanout")):
        changes[key] = {name:alternate(name, key, refs, sizes, cells, variants[graph][name])
                        for name in rows}
    sources = ["area/count.py", "area/estimate.py", "area/fanout.py", "area/hd.json",
               "area/results.json", "area/variants.json", "fused/keeper.spice", "pseudo/relay.spice",
               "io/sense.spice", "io/sense2.spice", "drive/sized.lef", "layout/boost.lef",
               "drive/tx.lef", "drive/tx_plan.json"]
    return dict(fanout=rows, grouped_tile=controls, timing_profiles=rates, replacements=changes,
                receivers=receivers(cells), spines_route=route_changes(cells),
                source_sha256={p:digest(SURF/p) for p in sources}, layout_sha256=views)


if __name__ == "__main__":
    result = report()
    path = PHYSICAL/"build/surfing/area/fanout.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")
    for name, row in result["fanout"].items():
        print(name, row["transistor_count"], "MOS,", row["prefill_um2"], "um^2")
