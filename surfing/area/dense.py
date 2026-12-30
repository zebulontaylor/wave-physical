"""Price timing-reset cells only after matching their extracted transistor graphs."""

from collections import Counter
from hashlib import sha256
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.area.compact import MATH, budget, write
from surfing.area.count import Library, inventory
from surfing.area.estimate import SURF, cost_groups, digest, footprints, pad_cost
from surfing.area.fanout import drawings, load, physical
from surfing.compact.design import drive, shorten
from surfing.layout.compare import combine_parallel, flatten, read
from surfing.lean import family
from surfing.lean.connected import circuit
from surfing.optimized.run import graph_hash
from surfing.tree.inventory import inventory as tree_cost


def checked_cells(profile):
    """Check the same width and wiring for both polarities on every drawn gate."""
    path = SURF/"dense"/profile
    report = load(path.with_suffix(".json"))
    sources = family.cells(**family.PROFILES[profile])
    source = (SURF/"and.spice").read_text()+"\n"+"\n".join(sources.values())
    if (sha256(source.encode()).hexdigest() != report["schematic_sha256"] or
            report["abutment"]["items"] or report["profile"] != profile):
        raise ValueError(f"Stale schematic or abutment check for {profile}")
    reference = read(source)
    text = path.with_suffix(".spice").read_text()
    extracted = read("\n".join(x for x in text.splitlines() if not x.startswith("C")))
    lef = footprints(path.with_suffix(".lef"), {k:k for k in MATH | {"sbuf"}})
    for name in lef:
        row = report["cells"][name]
        expected = combine_parallel(flatten(reference, name))
        actual = list(flatten(extracted, name))
        if (row["drc_errors"] or row["access_drc_errors"]
                or not row["mos_graph_match"] or not row["gds_roundtrip_match"]
                or row["drawn_fets"] != len(actual) or row["area_um2"] != lef[name]["area_um2"]
                or reference[name][0] != extracted[name][0]
                or Counter(expected) != Counter(combine_parallel(actual))):
            raise ValueError(f"{profile} drawing mismatch for {name}")
    views = {ext:digest(path.with_suffix("."+ext)) for ext in ("spice", "lef")}
    if not set(views.values()) <= set(report["sha256"].values()):
        raise ValueError(f"Stale layout report for {profile}")
    return sources, lef, report["cells"], views


def count(kind, profile, data, layouts, masters, control):
    deck = circuit(kind, 480)
    graph = deck["graph"]
    logical = graph_hash(graph)
    if kind == "cut2_psbuf":
        graph["nodes"] = [dict(n, op="psbuf") if n["op"] == "sbuf" else n for n in graph["nodes"]]
    text = {Path(p).name:(SURF/p).read_text() for p in ("and.spice", *deck["libs"])}
    if profile is None:
        layouts = layouts | {"sxor3":layouts["sxor3_keep"]}
        masters = masters | {"sxor3":masters["sxor3_keep"]}
    else:
        files, lef, cells, _ = data[profile]
        text.update(files)
        layouts = layouts | lef
        masters = masters | cells
    devices, caps = inventory(deck["deck"], Library(text.values()), graph)
    groups = cost_groups(devices, layouts)
    fingers = physical(dict(by_group=groups), masters)
    if set(k for k in caps if k.endswith("_pad")) != {"tree_pad"}:
        raise ValueError("Unpriced balance capacitors")
    pad = pad_cost(caps["tree_pad"])
    boundary = control["designs"]["pruned"]["area_um2"]
    plan = budget(groups, pad["double_height_um2"], boundary["flops"], boundary["clock"],
                  control["controls"])
    counts = {k:g["instances"] for k,g in groups.items()}
    if counts["surf_tx4"] != 64 or counts["surf_rx"] != 40 or len(caps["q_load"]) != 40:
        raise ValueError("Different boundary allowance required")
    return plan | dict(counts=counts, topology=kind, profile=profile,
                       transistor_count=sum(g["transistor_count"] for g in groups.values()),
                       drawn_fingers=fingers,
                       gate_width_um=round(sum(g["gate_width_um"] for g in groups.values()), 6),
                       pads=pad["loads"], pad_ff=pad["target_ff"], graph_sha256=logical,
                       deck_sha256=sha256(deck["deck"].encode()).hexdigest(),
                       library_sha256={k:sha256(v.encode()).hexdigest() for k,v in text.items()})


def terminal_sweep(rows, data):
    """Isolate the effect of removing output relays, including the changed tree."""
    graph = circuit("pruned", 480)["graph"]
    short = data["short"][1]
    joined = data["joined"][1]
    relay_um2 = short["sbuf"]["area_um2"]
    sweep = {}
    for depth in range(9):
        g = shorten(graph, depth)
        levels = Counter(n["level"] for n in g["nodes"])
        loads = dict(inputs=len(set(g["input_bits"])), levels=[levels[i] for i in range(1, g["depth"]+1)])
        tree = tree_cost(loads, 4, prune=True)
        counts = Counter(n["op"] for n in g["nodes"])
        relays = counts["sbuf"]
        saving = sum(n*(short[k]["area_um2"]-joined[k]["area_um2"]) for k,n in counts.items())
        variable = tree["area_um2"] + relays*relay_um2
        if depth == 0:
            fixed = rows["pruned_short"]["prefill_um2"]-variable
        sweep[str(depth)] = dict(relays=relays, tree_um2=tree["area_um2"],
                                 prefill_um2=round(fixed+variable, 6),
                                 joined_um2=round(fixed+variable-saving, 6))
    if (sweep["2"]["prefill_um2"] != rows["cut2_short"]["prefill_um2"]
            or sweep["2"]["joined_um2"] != rows["cut2_joined"]["prefill_um2"]):
        raise ValueError("Shortened graph and SPICE deck disagree")
    return sweep


def report():
    control = load("area/compact.json")
    layouts, masters, _ = drawings()
    data = {key:checked_cells(key) for key in ("primary", "single", "short", "strong", "joined", "inset")}
    cases = [("cut2", None), ("cut2_psbuf", None)]
    cases.extend(("pruned", key) for key in ("primary", "single", "short"))
    cases.extend(("cut2", key) for key in ("short", "strong", "joined", "inset"))
    cases.append(("tail3", "inset"))
    designs = {}
    for kind, profile in cases:
        name = kind if profile is None else f"{kind}_{profile}"
        designs[name] = count(kind, profile, data, layouts, masters, control)
    for row in designs.values():
        kind, profile = row["topology"], row["profile"]
        if profile not in ("short", "strong", "joined", "inset"):
            continue
        shifted = drive(circuit(kind, 480), 70)
        row["tt_480_plus70_deck_sha256"] = sha256(shifted["deck"].encode()).hexdigest()
        if kind == "tail3":
            faster = drive(circuit(kind, 430), 70)
            row["tt_430_plus70_deck_sha256"] = sha256(faster["deck"].encode()).hexdigest()
        extracted = family.cells(**family.PROFILES[profile+"_gds"])
        row["extracted_replacements_sha256"] = {k:sha256(v.encode()).hexdigest() for k,v in extracted.items()}
    return dict(designs=designs, layout_sha256={k:v[-1] for k,v in data.items()},
                terminal_sweep=terminal_sweep(designs, data),
                controls=control["controls"], script_sha256=digest(Path(__file__)),
                compact_sha256=digest(SURF/"area/compact.json"))


if __name__ == "__main__":
    write("dense.json", report())
