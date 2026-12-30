"""Recount the connected surfing decks and compare them with routed SKY130 controls."""

from collections import Counter
from hashlib import sha256
import json
from math import ceil, isfinite
from pathlib import Path
import re
from statistics import median
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
PHYSICAL = SURF.parent
sys.path.insert(0, str(PHYSICAL))
from surfing.area.count import Library, inventory

ARCHIVE = PHYSICAL.parent / "wave-lab/reports/calibration/results.json"
HD = json.loads((HERE / "hd.json").read_text())
SITE = HD["width_um"] * HD["height_um"]
CELLS = HD["cells"]
DUAL = {"sbuf", "sand", "sxor", "smaj"}
SUPPORT = {
    "spine_inv_wn0.7": "inv", "spine_inv_wn0.8": "inv", "spine_inv_wn0.95": "inv",
    "tree_inv_wn2.3": "tree_inv", "tree_inv_wn2.4": "tree_inv",
    "surf_tx": "surf_tx", "surf_rx": "surf_rx", "surf_tap": "surf_tap",
}


def footprints(path, names):
    text = path.read_text()
    rows = {}
    for key, name in names.items():
        macro = re.search(rf"^MACRO {name}\s+.*?SIZE (\S+) BY (\S+)", text, re.M | re.S)
        w, h = map(float, macro.groups())
        rows[key] = dict(macro=name, width_um=w, height_um=h, area_um2=round(w*h, 6))
    return rows


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def hd_cost(counts):
    fingers = sum(n*(CELLS[key]["n"]["fingers"] + CELLS[key]["p"]["fingers"])
                  for key, n in counts.items())
    width = sum(n*(CELLS[key]["n"]["width_nm"] + CELLS[key]["p"]["width_nm"])
                for key, n in counts.items())
    sites = sum(n*CELLS[key]["sites"] for key, n in counts.items())
    return dict(counts=counts, area_um2=round(SITE*sites, 6), fingers=fingers, gate_width_um=width/1000)


def references():
    archive = json.loads(ARCHIVE.read_text())
    rows = {**archive["layouts"], **archive["dots"], "compact_cut15": archive["compact_cut15"]}
    out = {}
    for key, raw in HD["references"].items():
        row = rows[key]
        result = hd_cost(raw["counts"])
        if (raw["sha256"] != row["sha256"]["routed.v"]
                or HD["sha256"]["sky130hd_tt.lib"] != row["sha256"]["sky130_fd_sc_hd__tt_025C_1v80.lib"]
                or round(result["area_um2"]) != row["routed_area_um2"]
                or sum(raw["clock"].values()) != row["clock_buffers"] + row["clock_dummy_loads"]):
            raise ValueError(f"Archive mismatch for {key}")
        out[key] = dict(**result, routed_v_sha256=raw["sha256"],
                        routed_area_um2=row["routed_area_um2"], clock=hd_cost(raw["clock"]),
                        clock_sinks=row["clock_sinks"], core_um=row["core_um"])
    return out


def column_rates():
    """Use 150 nm cells with at least two folded columns for the packing model."""
    rates = []
    for v in CELLS.values():
        cols = max(v["n"]["fingers"], v["p"]["fingers"])
        if v["n"]["lengths_nm"] == v["p"]["lengths_nm"] == [150] and cols >= 2:
            rates.append(v["sites"]/cols)
    return dict(sample_count=len(rates), low=min(rates), median=median(rates), high=max(rates))


RATES = column_rates()


def folded(devices, rate):
    """Pack the more populated transistor row and round up to a double-height site."""
    cols = max(sum(ceil(w*1000 / CELLS["inv_1"][t]["width_nm"] - 1e-9)
                   for p, w in devices if p == t) for t in "np")
    return 2*SITE*ceil(cols*rate/2)


def pad_cost(caps):
    """Find the minimum HD site count that reaches each individual load in fF."""
    choices = [(v["sites"], v["cap_ff"], name)
               for name, v in CELLS.items() if name.startswith("inv_")]
    best = [(0., [])]
    counts = Counter()
    double_sites = 0
    for target in caps:
        if not isfinite(target) or target < 0:
            raise ValueError("Expected a finite, nonnegative load")
        # At most this many sites. Keep the largest available capacitance.
        while best[-1][0] + 1e-9 < target:
            i = len(best)
            candidates = [(best[i-s][0]+c, [*best[i-s][1], name])
                          for s, c, name in choices if i >= s]
            best.append(max([best[-1], *candidates]))
        combo = next(combo for c, combo in best if c + 1e-9 >= target)
        counts.update(combo)
        double_sites += ceil(sum(CELLS[k]["sites"] for k in combo)/2)
    return dict(**hd_cost(counts), loads=len(caps), target_ff=round(sum(caps), 6),
                double_height_um2=round(2*SITE*double_sites, 6),
                proxy_ff=round(sum(n*CELLS[name]["cap_ff"] for name,n in counts.items()), 6))


def cost_groups(cells, layout):
    groups = {}
    for (name, devices), count in cells.items():
        key = name
        if name.endswith("_inv"):
            key += f"_wn{devices[0][1]:g}"
        if key in groups:
            raise ValueError(f"Ambiguous sizing for {key}")
        width = sum(w for _, w in devices)
        scenarios = {label:round(count*folded(devices, RATES[label]), 6)
                     for label in ["low", "median", "high"]}
        use_layout = key in layout
        area = count*layout[key]["area_um2"] if use_layout else scenarios["median"]
        groups[key] = dict(cell=name, instances=count, transistor_count=count*len(devices),
                           gate_width_um=round(count*width, 6),
                           n_width_um=round(count*sum(w for p,w in devices if p=="n"), 6),
                           p_width_um=round(count*sum(w for p,w in devices if p=="p"), 6),
                           area_um2=round(area, 6), measured_footprint=use_layout,
                           folded_estimate_um2=scenarios)
    return groups


def backbone_cost():
    """Compare the two timing sources in isolation at matching fanout."""
    from surfing.gasp.chain import chain
    from surfing.pulses.chain import spine

    lib = Library((SURF/p).read_text() for p in ["and.spice", "pulses/chain.spice", "gasp/gasp.spice"])
    rows = {}
    for depth in (3, 4, 10, 11, 16, 17):
        loads = [4]*(depth-1) + [3] if depth < 16 else None
        row = {}
        cases = [("clocked", spine, {}), ("gasp", chain, {})]
        if depth in (10, 11):
            cases.append(("clocked_wide", spine, dict(wn=1.4)))
        for name, generator, params in cases:
            fragment = generator(depth, prefix="b0_", loads=loads, **params)
            cells, caps = inventory("Timing chain\n" + fragment, lib)
            groups = cost_groups(cells, {})
            padding = pad_cost(caps.get("spine_pad", []))
            row[name] = dict(
                transistor_count=sum(g["transistor_count"] for g in groups.values()),
                gate_width_um=round(sum(g["gate_width_um"] for g in groups.values()), 6),
                pad_um2=padding["area_um2"], pad_ff=padding["target_ff"],
                area_um2=round(sum(g["area_um2"] for g in groups.values())+padding["area_um2"], 6))
        rows[str(depth)] = row
    return rows


def adders(layout):
    from surfing.arithmetic import add2

    sources = ("and.spice", "cells/dual.spice", "pulses/chain.spice", "io/io.spice")
    lib = Library((SURF/p).read_text() for p in sources)
    rows = {}
    for args in add2.trials():
        if args["name"] not in ("tt_add2", "tt_links", "tt_ports"):
            continue
        deck, _ = add2.deck(**args)
        cells, caps = inventory(deck, lib)
        groups = cost_groups(cells, layout)
        pad = pad_cost(caps["spine_pad"])
        rows[args["name"]] = dict(
            deck_sha256=sha256(deck.encode()).hexdigest(),
            transistor_count=sum(g["transistor_count"] for g in groups.values()),
            gate_width_um=round(sum(g["gate_width_um"] for g in groups.values()), 6),
            deck_um2=round(sum(g["area_um2"] for g in groups.values())+pad["area_um2"], 6),
            pad_um2=pad["area_um2"], instances={k:g["instances"] for k,g in groups.items()})
    return rows


def wires(caps):
    rows = {}
    for key, loads in caps.items():
        if key.endswith(("_pad", "_load")):
            continue
        layer = "met4" if key == "tree_branch" else "met2"
        metal = HD["metal"][layer]
        length = sum(loads)/metal["cap_ff_um"]
        rows[key] = dict(lumped_caps=len(loads), cap_ff=round(sum(loads), 6),
                         layer=layer, equivalent_um=round(length, 4),
                         equivalent_track_um2=round(length*metal["pitch_um"], 4))
    return rows


def estimate(name, refs, layout, variant="v1", candidate=None):
    from surfing.tile import run

    hd = None
    if candidate is not None:
        design = candidate
    elif variant == "registered":
        from surfing.sync.registered import design as synchronous

        design = synchronous(name)
        hd = {k:0 for k in refs["tile_cm3100"]["clock"]["counts"]}
        hd.update(dfxtp_1=0, clkdlybuf4s25_1=0)
    else:
        design = run.variant(name, variant)
    graph = design["graph"]
    sources = ["and.spice", *design["libs"]]
    lib = Library((SURF/p).read_text() for p in sources)
    cells, caps = inventory(design["deck"], lib, graph, hd)
    groups = cost_groups(cells, layout | footprints(SURF/"layout/support.lef", SUPPORT))
    ni, no = run.graph.WIDTHS[name]
    rails = 2*(len(graph["inputs"]) + len(graph["nodes"]))
    counts = Counter()
    for row in groups.values():
        counts[row["cell"]] += row["instances"]
    expected = Counter(n["op"] for n in graph["nodes"])
    if (any(counts[k] != expected[k] for k in DUAL | set(expected))
            or sum(v for k, v in counts.items() if k.startswith("surf_tx")) != ni
            or counts["surf_rx"] != no or len(caps["data_wire"]) != rails
            or len(caps["q_load"]) != no):
        raise ValueError("Incomplete datapath or boundary")
    pads = {k:pad_cost(v) for k, v in caps.items() if k.endswith("_pad")}
    cts = refs["tile_cm3100" if name == "tile" else "compact_mix1"]
    if ni + no != cts["clock_sinks"]:
        raise ValueError("Clock proxy needs matching sink count")
    boundary = hd_cost({"dfxtp_1":ni+no})
    if hd is not None and hd.pop("dfxtp_1") != ni+no:
        raise ValueError("Wrong registered interface size")
    if hd is not None:
        tree = Counter(line.split()[-1] for line in design["clock"]["cells_and_wires"]
                       if line.startswith("X"))
        if tree != cts["clock"]["counts"]:
            raise ValueError("Registered tree differs from the routed clock inventory")
        hd = Counter(hd) - tree
    root = hd_cost(hd or {})
    extras = boundary["area_um2"] + root["area_um2"] + cts["clock"]["area_um2"]
    pad_area = sum(v["double_height_um2"] for v in pads.values())
    hd_pad_area = sum(v["area_um2"] for v in pads.values())
    width = round(sum(v["gate_width_um"] for v in groups.values()), 6)
    deck_area = sum(v["area_um2"] for v in groups.values()) + pad_area
    total = round(deck_area + extras, 6)
    sensitivity = {label:round(hd_pad_area + extras + sum(v["folded_estimate_um2"][label]
                   for v in groups.values()), 6) for label in ["low", "median", "high"]}
    data_area = round(sum(g["area_um2"] for g in groups.values() if g["cell"] in DUAL), 6)
    measured = round(sum(g["area_um2"] for g in groups.values() if g["measured_footprint"]), 6)
    support = {label:round(measured + pad_area + extras + sum(v["folded_estimate_um2"][label]
               for v in groups.values() if not v["measured_footprint"]), 6) for label in ["low", "median", "high"]}
    ratios = {k:round(total / v["area_um2"], 6) for k,v in refs.items()
              if (k == "compact_mix1") == (name == "dot4")}
    hashes = {p:digest(SURF/p) for p in sources}
    hashes["run.sp"] = sha256(design["deck"].encode()).hexdigest()
    if variant == "registered":
        # The explicit tree replaces the clock allowance. Don't count it twice.
        return dict(prefill_um2=total, vs_reference_x=ratios, root_drivers=root,
                    boundary_flops=boundary, boundary_clock=cts["clock"],
                    deck_um2=total,
                    transistor_count=sum(v["transistor_count"] for v in groups.values()) +
                    boundary["fingers"] + root["fingers"] + cts["clock"]["fingers"],
                    gate_width_um=round(width + boundary["gate_width_um"] + root["gate_width_um"]
                                        + cts["clock"]["gate_width_um"], 6),
                    source_sha256=hashes, spine_wn_um=design["wn"])
    return dict(prefill_um2=total, deck_um2=round(deck_area, 6), vs_reference_x=ratios,
                variant=variant, spine_wn_um=design["wn"],
                data_layout_um2=data_area, fixed_layout_sensitivity_um2=support,
                drawn_cells_um2=measured, pad_um2=round(pad_area, 6),
                gate_width_um=width, transistor_count=sum(v["transistor_count"] for v in groups.values()),
                channel_area_um2=round(.15*width, 6),
                channel_and_flop_floor_um2=round(.15*width + boundary["area_um2"], 6),
                data_gates=len(graph["nodes"]), input_bits=ni, output_bits=no, levels=graph["depth"],
                data_rails=rails,
                data_sink_pins=2*(no + sum(len(n["args"]) for n in graph["nodes"])),
                by_group=groups, pads=pads, wires=wires(caps), q_load_ff=sum(caps["q_load"]),
                boundary_flops=boundary, boundary_clock=cts["clock"],
                all_folded_um2=sensitivity, source_sha256=hashes)


def report():
    from surfing.layout.cells import HEIGHT, surfing

    refs = references()
    lef = SURF/"layout/cells.lef"
    layout = footprints(lef, {k:k for k in DUAL})
    for k,row in layout.items():
        cell = surfing(k)
        if row["width_um"] != cell.width/1000 or row["height_um"] != HEIGHT/1000:
            raise ValueError(f"LEF size mismatch for {k}")
    files = [HERE/"hd.json", HERE/"estimate.py", HERE/"count.py",
             lef, SURF/"layout/support.lef", SURF/"sync/clock.json",
             SURF/"gasp/gasp.spice", SURF/"gasp/chain.py", SURF/"pulses/chain.py",
             PHYSICAL/"clock/results.json", PHYSICAL/"sensor/results.json"]
    controls = {k:v["area_um2"] for k,v in json.loads((PHYSICAL/"clock/results.json").read_text()).items()}
    controls["sensor"] = json.loads((PHYSICAL/"sensor/results.json").read_text())["area_um2"]
    return dict(references=refs, optional_control_um2=controls, sites_per_column=RATES,
                backbones=backbone_cost(), dual_rail_footprints=layout, adders=adders(layout),
                support_footprints=footprints(SURF/"layout/support.lef", SUPPORT),
                registered_tile=estimate("tile", refs, layout, variant="registered"),
                grouped_tile=estimate("tile", refs, layout, variant="v1b"),
                designs={name:estimate(name, refs, layout) for name in ["dot4", "tile"]},
                sha256={str(p.relative_to(PHYSICAL)):digest(p) for p in files})


if __name__ == "__main__":
    result = report()
    dest = PHYSICAL/"build/surfing/area"
    dest.mkdir(parents=True, exist_ok=True)
    (dest/"results.json").write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    for name, row in result["designs"].items():
        print(f"{name}: {row['transistor_count']} MOS, estimated {row['prefill_um2']:.0f} um^2")
