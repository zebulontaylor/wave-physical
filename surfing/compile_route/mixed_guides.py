"""Repair detours inside a pulse core while preserving its registered shell."""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
import re
import shutil

from surfing.compile_route import feedback, guides
from surfing.compile_route.guides import grid
from surfing.pre_rc.guide import RAW
from surfing.wires.report import digest, resistance


def install(path, script):
    script = guides.install(path, script)
    shutil.copyfile(Path(__file__), path/"mixed_guides.py")
    hook = path/"guides.tcl"
    hook.write_text(hook.read_text().replace("-B guides.py ", "-B mixed_guides.py "))
    return script


def plan(layout, row, boxes, pitch, die, macros):
    """Allow lower-metal detours only if all terminals have met2 access."""
    vertices, edges = grid.expand(boxes, pitch, die)
    keys = [row["driver"], *row["sinks"]]
    if len(keys) > guides.PIN_CELLS:
        return None
    access = [grid.access_cells(layout, k, vertices, pitch, macros) for k in keys]
    if not all(access):
        return None
    pins = set.union(*access)
    xs, ys, _ = zip(*pins)
    dx, dy = max(xs)-min(xs), max(ys)-min(ys)
    if len(pins) > guides.PIN_CELLS or (dx+5)*(dy+5) > guides.GRID_CELLS:
        return None
    # Only met2 through met5 enter the capacity snapshot. Never return
    # discarded met1 or li1 tracks to the pool of available routes.
    upper = {p for p in edges if p[2] >= 2}
    return dict(pins=pins, root=min(access[0]), edges=upper, lower=len(edges)-len(upper),
                excess=len(edges)-dx-dy)


def measure(plan, boxes, pitch, die):
    """Rank by grid length and worst path. Use met2/via2 proxies below met2."""
    vertices, edges = grid.expand(boxes, pitch, die)
    if not plan["pins"] <= vertices:
        raise ValueError("missing met2 access")
    via = sorted(p for p in vertices if (p[0], p[1], p[2]+1) in vertices)
    rc, pitch_um = RAW["resistance_ohm"], pitch/1000
    paths = [((x,y,z), (x+(z%2),y+1-z%2,z), rc[max(2,z)-2]*pitch_um)
             for x,y,z in sorted(edges)]
    paths.extend(((x,y,z), (x,y,z+1), rc[max(2,z)+2]) for x,y,z in via)
    values = resistance(paths, plan["root"], plan["pins"])
    cap = sum(RAW["cap_ff"][max(2,z)-2] for _,_,z in sorted(edges))*pitch_um
    return dict(steps=len(edges), vias=len(via), cap_ff=round(cap, 6), max_ohm=max(values.values()))


def candidates(layout, rows, peers, routes, pitch, die, macros):
    choices, skipped = [], Counter()
    for name, row in sorted(rows.items()):
        partner = peers.get(name)
        if partner and partner < name:
            continue
        group = (name, partner) if partner else (name,)
        if any(n not in rows or rows[n]["class"] not in ("data", "leaf", "branch") for n in group):
            skipped["external_or_timing"] += 1
            continue
        plans = {n:plan(layout, rows[n], routes[n], pitch, die, macros) for n in group}
        if not all(plans.values()):
            skipped["access_or_size"] += 1
            continue
        excess = max(p["excess"] for p in plans.values())
        if excess < 4:
            skipped["short"] += 1
            continue
        cap = {n:measure(p, routes[n], pitch, die)["cap_ff"] for n,p in plans.items()}
        peak = max(cap.values())
        score = (excess, round(2*peak-min(cap.values()),6), peak)
        choices.append((score, group, plans, cap))
    choices.sort(key=lambda item:(tuple(-x for x in item[0]), item[1]))
    skipped["search_budget"] = max(0, len(choices)-feedback.SEARCHES)
    return choices[:feedback.SEARCHES], dict(sorted(skipped.items()))


def repair(layout, routes, pitch, free, die, macros):
    rows, peers = guides.classes(layout.graph)
    if rows.keys() != routes.keys():
        raise ValueError("mixed guide inventory differs")
    if tuple(max(p[i] for p in free)+1 for i in (0,1)) != tuple(w//pitch for w in die):
        raise ValueError("die and capacity grid differ")
    # A terminal timing branch drives another inverter, while a leaf
    # connects the launch or fast pins of logic cells.
    for row in rows.values():
        if row["class"] == "leaf" and all(pin.endswith(":in") for pin in row["sinks"]):
            row["class"] = "branch"
    choices, skipped = candidates(layout, rows, peers, routes, pitch, die, macros)
    changed, revised, examined = {}, routes.copy(), []
    budget = min(feedback.MAX_GROUPS, max(1, (len(rows)+127)//128))
    groups = 0
    for _, group, plans, cap in choices:
        if groups >= budget:
            break
        examined.append(list(group))
        result = feedback.joint(group, plans, routes, free, pitch, die, cap,
                                lambda n,boxes:measure(plans[n], boxes, pitch, die))
        if not result:
            continue
        edited, before = result
        for name, (rects, edges, after) in edited.items():
            revised[name] = rects
            changed[name] = dict(family=rows[name]["class"], sinks=len(rows[name]["sinks"]),
                                 partner=peers.get(name), prior_excess=plans[name]["excess"],
                                 replaced_lower_steps=plans[name]["lower"],
                                 before=before[name], after=after,
                                 full_edges=sum(free[e] == 0 for e in edges))
        groups += 1
    return revised, dict(nets=len(rows), examined=examined, skipped=skipped,
                         groups=groups, group_budget=budget, changed=changed)


def run(folder, verify_only=False):
    path = Path(folder)
    graph = json.loads((path/"graph.json").read_text())
    if graph["topology"] != "compiled_registered":
        raise ValueError("expected a registered graph")
    raw = (path/"route.guide").read_text()
    routes = grid.parse(raw)
    if grid.serialize(routes) != raw:
        raise ValueError("guide parse did not round trip")
    pitch, free = grid.capacity((path/"capacity.tsv").read_text())
    layout = grid.CorePins(path, graph)
    macros = dict(re.findall(r"^MACRO (\w+)\s+(.*?)^END \1$", (path/"cells.lef").read_text(),
                             re.S | re.M))
    revised, info = repair(layout, routes, pitch, free, grid.die_size(path), macros)
    files = guides.FILES + ("mixed_guides.py", "guides.py", "guides.tcl")
    info.update(pitch_nm=pitch, sha256={f:digest(path/f) for f in files},
                feedback_sha256=digest(Path(feedback.__file__)))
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
        raise ValueError("mixed guides, import or source inputs changed")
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
