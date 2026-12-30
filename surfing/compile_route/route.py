"""Build the physical graph from the same pulse deck that drives SPICE."""

from collections import Counter
from graphlib import TopologicalSorter
from hashlib import sha256
import json
import re

from surfing.compact_route import route as cells
from surfing.compact_route.audit import spans
from surfing.compile import emit
from surfing.extracted.network import pin_names
from surfing.grouping.group import Placement
from surfing.pack_rows.place import DX, MARGIN
from surfing.wires import build, clearance
from surfing.wires.report import digest, distribution, group
from . import execute, recovery
from .place import NoFit, Seed, core_edge, read
from .planner import Recipe, legal, select


def write(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True, allow_nan=False)+"\n")


def connected(d, graph):
    """Verify every rail, including polarity swaps, from the lowering result."""
    g = d["graph"]
    nets = graph["nets"]
    pins = pin_names(graph)
    if len(pins) != sum(map(len, nets.values())):
        raise ValueError("incomplete SPICE pin map")
    # Only termination loads, the last chain inverter and unused shapers
    # on an otherwise active chain may have an open output.
    allowed = {f"b{i}_clk{len(taps)+2}" for i, taps in enumerate(d["pins"]["spines"])}
    allowed.update(f"b{i}_unused{j}" for i in range(len(d["pins"]["spines"])) for j in range(4))
    allowed.update(t for taps in d["pins"]["spines"] for t in taps)
    order = TopologicalSorter()
    for net, terms in nets.items():
        if len(terms) == 1 and net not in allowed:
            raise ValueError(f"unloaded signal {net}")
        driver, = (pin for pin, role in terms.items() if role == "output")
        for pin, role in terms.items():
            if role == "input":
                order.add(pin.split(":")[0], driver.split(":")[0])
    if set(order.static_order()) != graph["cells"].keys() | graph["ports"].keys():
        raise ValueError("unconnected cell or port")

    def pair(instance, a, b, index, invert=False):
        conn = graph["cells"][instance][1]
        expect = [f"t{index}", f"n{index}"]
        if [conn[a], conn[b]] != (expect[::-1] if invert else expect):
            raise ValueError(f"rail polarity or driver mismatch at {instance}:{a},{b}")

    # A physical transmitter launches one or two rail pairs on one pulse.
    # Several transmitters can still draw from the same logical data bit.
    bits = emit.launch_ids(g)
    groups = d["groups"]
    if ([index for bank in groups for index in bank] != g["inputs"]
            or any(len(bank) not in (1, 2) for bank in groups)):
        raise ValueError("transmitters do not partition the input pairs")
    launches = {}
    for i, bank in enumerate(groups):
        name = f"xtx{i}"
        kind, conn = graph["cells"][name]
        if kind != ("surf_tx" if len(bank) == 1 else "surf_tx2"):
            raise ValueError(f"wrong transmitter master on {name}")
        for j, index in enumerate(bank):
            a, b = ("one", "zero") if len(bank) == 1 else (f"t{j}", f"f{j}")
            pair(name, a, b, index)
            if conn["d"] != f"d{bits[index]}":
                raise ValueError(f"wrong input port on transmitter {i}")
        launches[bank[0]] = f"{name}:launch"
    if (("input_bits" in g and "tx_bits" not in d)
            or d.get("tx_bits", g["inputs"]) != [bits[i] for i in launches]):
        raise ValueError("transmitter input bits differ from the lowering")
    if d["pins"]["leaves"][0] != [f"f{i}" for i in launches]:
        raise ValueError("transmitter launches differ from the pulse bank")
    selection = d.get("selection")
    if selection is not None and selection.keys() != {n["id"] for n in g["nodes"]}:
        raise ValueError("timing selection must cover every logic gate")
    untimed = {i for i, mode in (selection or {}).items() if mode == "off"}
    for node in g["nodes"]:
        k = f"xg{node['id']}"
        kind, conn = graph["cells"][k]
        static = node["id"] in untimed
        expected = node["op"] + ("_static" if static else "")
        if kind != expected or ("fast" in conn) == static:
            raise ValueError(f"wrong operation on {k}")
        for j, (index, inv) in enumerate(zip(node["args"], node["invert"], strict=True)):
            pin = "abc"[j]
            pair(k, pin+"t", pin+"f", index, inv)
        pair(k, "yt", "yf", node["id"])
    for j, i in enumerate(g["outputs"]):
        pair(f"xrx{j}", "one", "zero", i, g["output_invert"][j])
        conn = graph["cells"][f"xrx{j}"][1]
        if conn["q"] != f"q{j}" or conn["clear"] != "clear":
            raise ValueError(f"wrong output or clear port on receiver {j}")
    layers = emit.levels(g)
    banks = [[f"f{i}" for i in launches]] + [[f"f{i}" for i in bank if i not in untimed]
                                            for bank in layers[1:]]
    if d["pins"]["leaves"] != banks:
        raise ValueError("timing leaves differ from the selected pulse sinks")
    for level, bank in enumerate(layers):
        for i in bank if level else launches:
            if i in untimed:
                if f"f{i}" in graph["branches"]:
                    raise ValueError(f"unexpected pulse on static gate {i}")
                continue
            leaf, load = graph["branches"][f"f{i}"]
            expected = f"xg{i}:fast" if level else launches[i]
            match = re.fullmatch(rf"p(\d+)_{level}_l\d+", leaf)
            if load != expected or not match:
                raise ValueError(f"wrong pulse level or connection at {expected}")
            branch = graph["cells"]["x"+leaf][1]["in"]
            tap = graph["cells"]["x"+branch][1]["in"]
            if (tap != f"b{match[1]}_{level}" or graph["cells"]["x"+tap][0] != "surf_tap"
                    or graph["nets"][leaf].get(load) != "input"):
                raise ValueError(f"pulse at {expected} does not come from its tap")


def placement_report(layout):
    graph = layout.graph
    legal(layout)
    counts = Counter(layout.kind(k) for k in layout.instances)
    widths = {k: layout.lef[k][0]//DX for k in counts}
    if counts != graph["counts"] or any(graph["widths"][k] != w for k, w in widths.items()):
        raise ValueError("floorplan does not match the placed masters")
    area = Counter()
    logic_kinds = graph.get("logic_kinds", cells.DATA)
    for kind, n in counts.items():
        family = ("logic" if kind in logic_kinds else
                  "io" if kind in ("surf_tx", "surf_tx2", "surf_rx") else "timing")
        area[family] += n*widths[kind]
    if round(sum(area.values())*build.SITE, 4) != graph["cell_area_um2"]:
        raise ValueError("placed area differs from LEF and cell counts")
    sites = int(layout.rows[0][3])
    core = round(len(layout.rows)*sites*build.SITE, 4)
    die = graph["core_um"] + 2*MARGIN/1000
    return dict(design=graph["design"], profile=graph["profile"], counts=counts, widths=widths,
                physical_cells=len(layout.instances), rows=len(layout.rows), sites_per_row=sites,
                occupied_um2={k: round(v*build.SITE, 4) for k, v in area.items()},
                cell_area_um2=graph["cell_area_um2"], placed_core_area_um2=core,
                utilization=round(graph["cell_area_um2"]/core, 7), die_um=[die, die],
                ports=len(layout.ports), spines=graph["spines"], depth=graph["depth"],
                nets=Counter(group(k) for k, pins in graph["nets"].items() if len(pins)>1),
                unloaded=sorted(k for k, pins in graph["nets"].items() if len(pins)==1),
                sink_pins=sum(len(pins)-1 for pins in graph["nets"].values()), hpwl_um=spans(layout))


def prepare(path, lower, vectors, *, folded=True, weak=False, recipe=Recipe(), optimizer=None, scorer=None,
            spread=False, partition=False, wire_control=None, selection=None):
    d = emit.design(json.loads(lower.read_text()), emit.vectors(vectors), folded=folded, weak=weak,
                    selection=selection)
    interfaces = d.get("interfaces")
    graph = build.connectivity(d["deck"], interfaces=interfaces)
    connected(d, graph)
    kinds = cells.generated_controls(d["deck"], graph, emit.LADDER)
    if kinds != d["physical_kinds"] or any(k.startswith("pad") for k in kinds.values()):
        raise ValueError("SPICE masters disagree with generated width ladder or contain proxy pads")
    if selection is None:
        logic = emit.library(d["profile"], cells.DATA)
        controls = sorted(set(kinds.values())-set(cells.DATA))
        support = emit.library("narrow", controls)
        libraries = [(logic, cells.DATA), (support, controls)]
    else:
        libraries = emit.libraries(d)
    widths, macros = {}, {}
    for lef, names in libraries:
        if macros.keys() & set(names):
            raise ValueError(f"duplicate generated masters in {lef.name}")
        macros.update(build.read_macros(lef.read_text(), widths, names, interfaces=interfaces))
    area = sum(widths[k] for k in kinds.values()) * build.SITE
    depth, chains = d["graph"]["depth"], len(d["pins"]["spines"])
    graph.update(design=d["name"], depth=depth, spines=chains, profile=d["profile"],
                 topology="compiled", control_profile="narrow", ladder=emit.LADDER,
                 padfree=True, physical_kinds=kinds, core_um=core_edge(area, recipe.utilization, depth, chains),
                 deck_sha256=sha256(d["deck"].encode()).hexdigest(), lower_sha256=digest(lower),
                 vectors_sha256=digest(vectors))
    path.mkdir(parents=True)
    (path/"source.spice").write_text(d["deck"])
    if selection is None:
        graph.update(dense_spice_sha256=digest(logic.with_suffix(".spice")),
                     narrow_spice_sha256=digest(support.with_suffix(".spice")))
        alternate = logic if "sxor3" in kinds.values() else None
        build.write_inputs(path, graph, recipe.utilization, logic, support, alternate=alternate,
                           support_names=controls)
    else:
        hashes = {p.name: digest(p) for lef, _ in libraries for p in (lef, lef.with_suffix(".spice"))}
        data = sorted({kinds[f"xg{node['id']}"] for node in d["graph"]["nodes"]})
        graph.update(interfaces=interfaces, logic_kinds=data, library_sha256=hashes, widths=widths,
                     selection={str(i): mode for i, mode in d["selection"].items()})
        build.write_inputs(path, graph, recipe.utilization, generated=macros)
    lef = (path/"cells.lef").read_text()
    edges = clearance.cell_edges(lef)
    if edges.keys() != set(graph["physical_kinds"].values()):
        raise ValueError("missing or extra physical masters")
    for kind, (_, _, conflicts) in edges.items():
        if build.macro_text(lef, kind) != macros[kind]:
            raise ValueError(f"changed geometry or proxy LEF for {kind}")
        if conflicts:
            raise ValueError(f"{kind} met2 shape near a power rail: {conflicts[0]}")
    layout = Seed(d, graph, lef)
    seed = spans(layout)
    layout.refine(seed=recipe.seed)
    if recipe != Recipe() or optimizer is not None or scorer is not None:
        layout, proposal = select(layout, recipe, optimizer=optimizer, scorer=scorer)
        write(path/"plan.json", proposal)
    if spread:
        from .spread import choose
        layout, comparison = choose(layout)
        write(path/"spread.json", comparison)
    if partition or wire_control is not None:
        from .partition import choose
        if partition:
            layout, comparison, _ = choose(layout, recipe.seed)
            write(path/"partition.json", comparison)
        if wire_control is not None:
            layout, _, snapshot = choose(layout, recipe.seed, wire_control)
            write(path/"wire_control.json", snapshot)
    (path/"placement.tcl").write_text(layout.tcl())
    report = placement_report(layout)
    report.update(seed_hpwl_um=seed, met2_edge_conflicts=0,
                  sha256={f:digest(path/f) for f in ("graph.json","source.spice","cells.lef",
                                                     "placement.tcl","floorplan.tcl","graph.v")})
    write(path/"preflight.json", report)
    return d, layout


def validate(path, d, planned):
    """Compare DEF with the exact planned poses and bind the distributed SPICE deck."""
    routed = build.check_source(path, require_route=True)
    inputs = json.loads((path/"inputs.json").read_text())
    for name, expected in {**inputs, **routed["sha256"]}.items():
        if name.startswith("sky130hd."):
            continue
        if digest(path/name) != expected:
            raise ValueError(f"changed route file {name}")
    placed = Placement(path)
    if (placed.instances != planned.instances or placed.ports != planned.ports
            or placed.rows != planned.rows or placed.fixed != planned.fixed):
        raise ValueError("DEF poses, ports or rows differ from the plan")
    summary = placement_report(placed)
    placement = (path/"placed.def").read_text()
    die = round(1000*summary["die_um"][0])
    if f"DIEAREA ( 0 0 ) ( {die} {die} ) ;" not in placement:
        raise ValueError("die boundary differs from the floorplan")
    clear = clearance.check((path/"cells.lef").read_text(), placement)
    if clear != json.loads((path/"clearance.json").read_text()):
        raise ValueError("PDN clearance report differs from the placed DEF")
    deck = emit.layout(d, route=path)
    annotation = deck["annotation"]
    if (clear["violations_nm"] or clear["instances"] != summary["physical_cells"]
            or not routed["routed"] or routed["router_violations"]
            or routed["routed_nets"] != sum(summary["nets"].values())
            or routed["sink_pins"] != summary["sink_pins"]
            or routed["placed_core_area_um2"] != summary["placed_core_area_um2"]
            or annotation["connected_pins"] != sum(len(c) for _, c in placed.graph["cells"].values())
            or not annotation["coupled"]):
        raise ValueError("incomplete signal, clearance or extracted network checks")
    loads = json.loads((path/"rc.json").read_text())
    differences = [abs(v["cap_ff"]-loads["n"+k[1:]]["cap_ff"])
                   for k,v in loads.items() if group(k) == "data" and k.startswith("t")]
    summary.update(annotation=annotation, clearance=clear, pair_delta_ff=distribution(differences),
                   replay_deck_sha256=sha256(deck["deck"].encode()).hexdigest(),
                   results_sha256=digest(path/"results.json"))
    summary.update({k:routed[k] for k in ("routed","routed_nets","router_violations","statistics",
                                          "sha256","wire_length_um","openroad")})
    return summary


def verify_audit(path, d, planned):
    if not (path/"audit.json").is_file():
        raise ValueError(f"route has no completed audit at {path/'audit.json'}")
    if validate(path, d, planned) != json.loads((path/"audit.json").read_text()):
        raise ValueError("saved route audit differs from the rebuilt report")
    if (path/"execution.json").exists():
        execute.verify(path)


def check_hardware(path, lower, vectors, *, folded=True, weak=False):
    """Bind new stimuli to an audited route. Reuse only the original physical circuit."""
    if not (path/"audit.json").is_file():
        raise ValueError(f"route has no completed audit at {path/'audit.json'}")
    recovery.verify(path)
    planned = read(path)
    graph = planned.graph
    if graph["lower_sha256"] != digest(lower):
        raise ValueError("lowered graph differs from the routed graph")
    d = emit.design(json.loads(lower.read_text()), emit.vectors(vectors), folded=folded, weak=weak)
    physical = build.connectivity(d["deck"])
    connected(d, physical)
    for key in ("ports", "cells", "nets", "branches"):
        if graph[key] != physical[key]:
            raise ValueError(f"replay circuit has different {key}")
    if d["physical_kinds"] != graph["physical_kinds"] or d["profile"] != graph["profile"]:
        raise ValueError("replay circuit selects different generated cells")
    # Reproduce the recorded audit with its own stimulus, then separately
    # bind the new burst. Neither operation rewrites the reference route.
    original = dict(d, deck=(path/"source.spice").read_text())
    verify_audit(path, original, planned)
    return emit.layout(d, route=path)["annotation"]


def run(path, lower, vectors, *, folded=True, weak=False, inputs_only=False, guides=False, recipe=Recipe(),
        optimizer=None, scorer=None, attempts=1, stagnation=0, guide_control=None, spread=False,
        partition=False, wire_control=None, drt_iterations=None, detour_limit_ff=None,
        ripup=False, ripup_batch=False,
        timeout=execute.TIMEOUT, lock_timeout=execute.LOCK_TIMEOUT):
    if guide_control is not None and (guides or attempts != 1):
        raise ValueError("guide feedback needs one placement matching the reference")
    if wire_control is not None and attempts != 1:
        raise ValueError("wire feedback needs one placement matching the reference")

    def attempt(folder, current):
        try:
            d, layout = prepare(folder, lower, vectors, folded=folded, weak=weak, recipe=current,
                                optimizer=optimizer, scorer=scorer, spread=spread,
                                partition=partition, wire_control=wire_control)
        except NoFit as error:
            write(folder/"placement_failure.json", dict(failure="NoFit", error=str(error)))
            raise
        execute.route(folder, layout.graph, inputs_only=inputs_only, reserve=.10, iteration_reports=True,
                      guides=guides, timeout=timeout, lock_timeout=lock_timeout, stagnation=stagnation,
                      guide_control=guide_control, drt_iterations=drt_iterations, detour_limit_ff=detour_limit_ff,
                      ripup=ripup, ripup_batch=ripup_batch)
        if not inputs_only:
            try:
                write(folder/"audit.json", validate(folder, d, layout))
                execute.finish(folder)
            except Exception as error:
                execute.record_failure(folder, error)
                raise

    recovery.recover(path, recipe, attempts, attempt)
