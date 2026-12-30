"""Retarget compiled pulse wires without moving cells or changing data logic."""

from copy import deepcopy
from hashlib import sha256
import json
import re

from surfing.compile import emit
from surfing.compile_rc import estimate_net
from surfing.compile_route import partition, route
from surfing.tree.tree import PAD_FF
from surfing.wires.build import connectivity
from .search import assign, bank, inventory, level


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def identity(d, graph):
    """Exclude the burst, period and corner so the same hardware can take fresh words."""
    return digest(dict(logic=d["graph"], hardware=d["physical_kinds"], profile=d["profile"],
                       devices=graph["cells"], branches=graph["branches"], pins=d["pins"]))


# Keep the resistance and both half-capacitances attached to their destination.
_SECTION = re.compile(
    r"^Cwire(p\d+_\d+_l\d+)p(\d+)a \1 (0 \S+)\n"
    r"R\1p\2 \1 (f\d+) (\S+)\nCwire\1p\2b \4 (0 \S+)$", re.M)


def _rewire(deck, targets):
    seen = set()
    slots = {}

    def replace(match):
        _, _, near, alias, resistor, far = match.groups()
        if alias not in targets or alias in seen:
            raise ValueError(f"unknown or duplicate pulse section {alias}")
        seen.add(alias)
        leaf = targets[alias]
        k = slots.get(leaf, 0)
        slots[leaf] = k+1
        label = f"{leaf}p{k}"
        return (f"Cwire{label}a {leaf} {near}\nR{label} {leaf} {alias} {resistor}\n"
                f"Cwire{label}b {alias} {far}")

    output = _SECTION.sub(replace, deck)
    if seen != targets.keys():
        raise ValueError("incomplete pulse wire sections")
    return output


def rebind(d, plan):
    """Apply a level-preserving plan to a newly emitted logical design."""
    expected = connectivity(d["deck"])
    if not d["padfree"] or identity(d, expected) != plan["input_sha256"]:
        raise ValueError("pulse plan belongs to a different circuit")
    route.connected(d, expected)
    leaves, pins = inventory(expected)
    targets = plan["assignment"]
    cross = plan["cross_spines"]
    if type(cross) is not bool or targets.keys() != pins.keys() or set(targets.values()) != leaves.keys():
        raise ValueError("pulse plan changes the leaf or sink inventory")
    for alias, target in targets.items():
        src, pin = expected["branches"][alias]
        if bank(src, cross) != bank(target, cross):
            raise ValueError(f"pulse changed level or restricted tap at {alias}")
        if src != target:
            expected["branches"][alias][0] = target
            expected["nets"][target][pin] = expected["nets"][src].pop(pin)
            name, port = pin.split(":")
            expected["cells"][name][1][port] = target
    new, _ = inventory(expected)
    if any(len(new[n]) != len(leaves[n]) for n in new if level(n) == 0):
        raise ValueError("transmitter fanout changed")
    proposal = dict(d, deck=_rewire(d["deck"], targets))
    actual = connectivity(proposal["deck"])
    if actual != expected or emit.generated_controls(proposal["deck"], actual, emit.LADDER) != d["physical_kinds"]:
        raise ValueError("rewired SPICE changed an unrelated connection or master")
    route.connected(proposal, actual)
    if identity(proposal, actual) != plan["output_sha256"]:
        raise ValueError("changed pulse assignment")
    return proposal


def _metrics(layout, leaf):
    estimate = estimate_net(layout, leaf)
    count = len(estimate["sinks"])
    pin_ff = PAD_FF * count * (1 if level(leaf) else 2)
    return dict(estimated_ff=round(estimate["cap_ff"], 6),
                with_proxy_ff=round(estimate["cap_ff"] + pin_ff, 6), sinks=count,
                hpwl_um=estimate["hpwl_um"], estimated_ohm=round(estimate["max_res_ohm"], 6))


def _summary(rows):
    return dict(peak_ff=max(r["estimated_ff"] for r in rows),
                total_ff=round(sum(r["estimated_ff"] for r in rows), 6),
                peak_with_proxy_ff=max(r["with_proxy_ff"] for r in rows),
                peak_ohm=max(r["estimated_ohm"] for r in rows))


def regroup(d, layout, *, control, cross_spines=False):
    """Return a fresh design, placement and plan based on a verified routed control."""
    route.placement_report(layout)
    graph = layout.graph
    typed = connectivity(d["deck"])
    if (any(typed[k] != graph[k] for k in ("ports", "cells", "nets", "branches"))
            or graph["deck_sha256"] != sha256(d["deck"].encode()).hexdigest()
            or graph["physical_kinds"] != d["physical_kinds"] or graph["profile"] != d["profile"]):
        raise ValueError("pulse placement differs from the logical source")
    snapshot = partition.control(layout, control)
    measured = snapshot.pop("measured")
    targets = assign(layout, measured, cross_spines)
    raw = connectivity(_rewire(d["deck"], targets))
    plan = dict(control=snapshot, cross_spines=cross_spines, assignment=targets,
                input_sha256=identity(d, typed), output_sha256=identity(d, raw))
    edited = rebind(d, plan)
    revised = deepcopy(layout)
    revised.graph.update({k: raw[k] for k in ("cells", "branches", "nets")})
    revised.graph["deck_sha256"] = sha256(edited["deck"].encode()).hexdigest()
    route.placement_report(revised)

    old = {a: graph["branches"][a][0] for a in targets}
    plan["changed_pins"] = sum(old[a] != t for a, t in targets.items())
    plan["changed_spines"] = sum(bank(old[a], False) != bank(t, False) for a, t in targets.items())
    plan["leaves"], plan["parents"] = {}, {}
    for n in sorted(set(old.values())):
        parent = graph["cells"]["x"+n][1]["in"]
        plan["leaves"][n] = dict(parent=parent, control=measured[n], before=_metrics(layout, n),
                                  after=_metrics(revised, n))
        plan["parents"][parent] = dict(control=measured[parent],
                                        estimated_ff=round(estimate_net(layout, parent)["cap_ff"], 6))
    for field in ("before", "after"):
        plan[field] = _summary([r[field] for r in plan["leaves"].values()])
    return edited, revised, plan


def bind_route(d, path):
    """Use only the assignment staged and audited with this routed implementation."""
    from surfing.compile_route import execute
    from surfing.wires.report import digest as file_digest

    execute.verify(path)
    inputs = json.loads((path/"inputs.json").read_bytes())
    if inputs.get("regroup.json") != file_digest(path/"regroup.json"):
        raise ValueError("route did not use this pulse assignment")
    return rebind(d, json.loads((path/"regroup.json").read_bytes()))
