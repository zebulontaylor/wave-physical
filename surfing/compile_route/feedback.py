"""Reroute capacitive detours using extracted loads from a matched layout."""

from argparse import ArgumentParser
from collections import ChainMap, Counter
from itertools import permutations
import json
from pathlib import Path
import re
import shutil

from surfing.compile_route import guides
from surfing.compile_route.guides import digest, grid

INPUTS = ("source.spice", "graph.json", "cells.lef", "floorplan.tcl", "placement.tcl")
MATCH = INPUTS + ("placed.def", "route.guide", "routing_reserve")
CONTROL = "guide_control.json"
SEARCHES = 32
MAX_GROUPS = 12


def install(path, script, *, control):
    """Snapshot the reference into the attempt so replay needs no live paths."""
    from surfing.compile_route.guide_report import results

    if (control/"repaired.guide").exists():
        raise ValueError("feedback needs a control with original global guides")
    for filename in INPUTS:
        if digest(control/filename) != digest(path/filename):
            raise ValueError(f"unmatched control {filename}")
    report, rc = results(control)
    snapshot = dict(matched={f:digest(control/f) for f in MATCH},
                    rc_sha256=report["sha256"]["rc.json"],
                    spef_sha256=report["sha256"]["routed.spef"],
                    cap_ff={k:v["cap_ff"] for k,v in sorted(rc.items())})
    script = guides.install(path, script)
    (path/CONTROL).write_text(json.dumps(snapshot, indent=2, allow_nan=False)+"\n")
    shutil.copyfile(Path(__file__), path/"feedback.py")
    hook = path/"guides.tcl"
    hook.write_text(hook.read_text().replace("-B guides.py ", "-B feedback.py "))
    return script


def candidates(layout, rows, peers, routes, pitch, die, macros, cap):
    """Rank a rail pair once. A long, balanced pair can still have two detours."""
    choices, skipped = [], Counter()
    for net, row in sorted(rows.items()):
        partner = peers.get(net)
        if partner and partner < net:
            continue
        group = (net, partner) if partner else (net,)
        if any(k not in rows or rows[k]["class"] not in ("data", "leaf") for k in group):
            skipped["external_or_timing"] += 1
            continue
        plans = {}
        for name in group:
            if any(rect[-1] < 2 for rect in routes[name]):
                break
            vertices, edges = grid.expand(routes[name], pitch, die)
            keys = [rows[name]["driver"], *rows[name]["sinks"]]
            if len(keys) > guides.PIN_CELLS:
                break
            access = [grid.access_cells(layout, k, vertices, pitch, macros) for k in keys]
            if not all(access):
                break
            pins = set.union(*access)
            xs, ys, _ = zip(*pins)
            cells = (max(xs)-min(xs)+5)*(max(ys)-min(ys)+5)
            if len(pins) > guides.PIN_CELLS or cells > guides.GRID_CELLS:
                break
            span = max(xs)-min(xs)+max(ys)-min(ys)
            plans[name] = dict(pins=pins, root=min(access[0]), edges=edges, excess=len(edges)-span)
        if len(plans) != len(group):
            skipped["access_or_size"] += 1
            continue
        excess = max(p["excess"] for p in plans.values())
        if excess < 2:
            skipped["short"] += 1
            continue
        peak = max(cap[n] for n in group)
        delta = peak - min(cap[n] for n in group)
        # Give a heavy, asymmetric data pair precedence over a marginally
        # shorter timing leaf. The net names resolve only exact ties.
        score = (partner is not None, round(peak+delta,6), excess, peak)
        choices.append((score, group, plans))
    choices.sort(key=lambda item:(tuple(-x for x in item[0]), item[1]))
    skipped["budget"] = max(0, len(choices)-SEARCHES)
    return choices[:SEARCHES], dict(sorted(skipped.items()))


def propose(plan, free, pitch, die, before, cap, evaluate):
    """Keep the old route unless a shorter one saves at least 1 fF."""
    pins = plan["pins"]
    if len(pins) < 2 or plan["excess"] < 2:
        return None
    best = None
    for vertices, edges in guides.alternatives(pins, plan["root"], free, set()):
        if not pins <= vertices or any(free[e] < 1 for e in edges):
            raise ValueError("feedback lost access or exceeded track budget")
        if len(edges)+2 > before["steps"]:
            continue
        rects = grid.strips(vertices, edges, pitch)
        # A boundary tile includes the sub-pitch sliver at the die edge.
        rects = [(x,y,die[0] if u == die[0]//pitch*pitch else u,
                  die[1] if v == die[1]//pitch*pitch else v,z) for x,y,u,v,z in rects]
        after = evaluate(rects)
        if (after["cap_ff"]+1 > min(cap, before["cap_ff"]) or
                after["max_ohm"] > before["max_ohm"] or after["vias"] > before["vias"]+2):
            continue
        pressure = guides.crowding(edges, free, set())
        key = (after["cap_ff"], pressure, after["max_ohm"], after["vias"], rects)
        if best is None or key < best[0]:
            best = key, rects, edges, after
    return best[1:] if best else None


def joint(group, plans, routes, free, pitch, die, cap, evaluate):
    """Release both rails provisionally. Keep only a feasible joint replacement."""
    before = {n:evaluate(n, routes[n]) for n in group}
    released = Counter(e for n in group for e in plans[n]["edges"])
    old_delta = abs(cap[group[0]]-cap[group[-1]])
    best = None
    for order in permutations(group):
        slots = ChainMap({e:free[e]+used for e,used in released.items()}, free)
        edited, claimed = {}, Counter()
        for name in order:
            choice = propose(plans[name], slots, pitch, die, before[name], cap[name],
                             lambda boxes:evaluate(name, boxes))
            if choice:
                edited[name] = choice
                edges = choice[1]
            else:
                edges = plans[name]["edges"]
            if any(slots[e] < 1 for e in edges):
                break
            claimed.update(edges)
            for e in edges:
                slots[e] -= 1
        else:
            if not edited:
                continue
            # One to two grid steps of quantization error are common on
            # paired pins that land on opposite sides of a grid boundary.
            loads = [edited[n][2]["cap_ff"] if n in edited else cap[n] for n in group]
            delta = max(loads)-min(loads)
            if delta > max(old_delta, 2.0):
                continue
            key = (max(loads), sum(loads), delta, sum(slots[e] == 0 for e in claimed), order)
            if best is None or key < best[0]:
                best = key, edited, claimed, before
    if best is None:
        return None
    _, edited, claimed, before = best
    for e in set(released) | set(claimed):
        free[e] += released[e]-claimed[e]
    return edited, before


def repair(layout, routes, pitch, free, die, macros, model, cap):
    rows, peers = guides.classes(layout.graph)
    if rows.keys() != routes.keys() or cap.keys() != rows.keys():
        raise ValueError("guide or baseline capacitance inventory differs")
    if tuple(max(p[i] for p in free)+1 for i in (0,1)) != tuple(w//pitch for w in die):
        raise ValueError("die and capacity grid differ")
    choices, skipped = candidates(layout, rows, peers, routes, pitch, die, macros, cap)
    changed, revised, examined = {}, routes.copy(), []

    def evaluate(name, rects):
        return guides.measure(layout, rows[name], rects, pitch, model, die)

    # Disturb few neighbours. Only try a timing leaf if no signal pair
    # had a feasible replacement. Large blocks still have fixed limits.
    budget = min(MAX_GROUPS, max(1, (len(rows)+127)//128))
    groups = 0
    for score, group, plans in choices:
        if groups == budget or (groups and not score[0]):
            break
        examined.append(list(group))
        result = joint(group, plans, routes, free, pitch, die, cap, evaluate)
        if not result:
            continue
        edited, before = result
        for name, (rects, edges, after) in edited.items():
            revised[name] = rects
            changed[name] = dict(family=rows[name]["class"], sinks=len(rows[name]["sinks"]),
                                 partner=peers.get(name), prior_excess=plans[name]["excess"],
                                 before=before[name], after=after, extracted_control_ff=cap[name],
                                 full_edges=sum(free[e] == 0 for e in edges))
        groups += 1
    return revised, dict(nets=len(rows), examined=examined, skipped=skipped, groups=groups,
                         group_budget=budget, changed=changed)


def run(folder, verify_only=False):
    path = Path(folder)
    control = json.loads((path/CONTROL).read_text())
    for key in MATCH:
        if control["matched"][key] != digest(path/key):
            raise ValueError(f"feedback control differs at {key}")
    raw = (path/"route.guide").read_text()
    routes = grid.parse(raw)
    if grid.serialize(routes) != raw:
        raise ValueError("guide parse did not round trip")
    pitch, free = grid.capacity((path/"capacity.tsv").read_text())
    macros = dict(re.findall(r"^MACRO (\w+)\s+(.*?)^END \1$", (path/"cells.lef").read_text(),
                             re.S | re.M))
    model = guides.guide.DEFAULT
    revised, info = repair(guides.Placement(path), routes, pitch, free, grid.die_size(path),
                           macros, json.loads(model.read_text()), control["cap_ff"])
    files = guides.FILES + (CONTROL, "feedback.py", "guides.py", "guides.tcl")
    info.update(pitch_nm=pitch, sha256={f:digest(path/f) for f in files},
                prior_spef_sha256=control["spef_sha256"], prior_rc_sha256=control["rc_sha256"])
    info["sha256"][model.name] = digest(model)
    record, saved = path/"repairs.json", path/"repaired.guide"
    text = grid.serialize(revised)
    if not verify_only:
        saved.write_text(text)
        record.write_text(json.dumps(info, indent=2)+"\n")
        return info
    imported = grid.parse((path/"imported.guide").read_text())
    if (saved.read_text() != text or record.read_text() != json.dumps(info, indent=2)+"\n"
            or imported.keys() != revised.keys()
            or any(Counter(imported[n]) != Counter(revised[n]) for n in revised)):
        raise ValueError("feedback guides, import or source inputs changed")
    for name in ("repaired.guide", "repairs.json", "imported.guide"):
        info["sha256"][name] = digest(path/name)
    return info


def verify(path):
    return run(path, True)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    info = run(args.path, args.verify)
    print("Verified" if args.verify else "Changed", len(info["changed"]), "of", info["nets"])
