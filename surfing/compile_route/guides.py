"""Run one capacity-limited global-guide pass before detailed routing."""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
import re
import shutil

from surfing.compact_repairs import guides as grid
from surfing.grouping.group import Placement, hpwl
from surfing.pre_rc import guide
from surfing.wires.report import digest

# Bound both the number of searches and the work in a search. The old tree
# builder enumerates every first sink and grows a tree from that choice.
SEARCHES = 64
PIN_CELLS = 16
GRID_CELLS = 2048
FILES = ("cells.lef", "graph.json", "placed.def", "capacity.tsv", "route.guide")


def install(path, script):
    """Insert a capacity snapshot, guide replacement and import check after GRT."""
    marker = "report_wire_length -global_route -summary\n"
    if script.count(marker) != 1 or "source guides.tcl" in script:
        raise ValueError("expected a single global-route report")
    shutil.copyfile(Path(grid.__file__).with_name("guides.tcl"), path/"guides.tcl")
    shutil.copyfile(Path(__file__), path/"guides.py")
    return script.replace(marker, marker+"source guides.tcl\n")


def classes(graph):
    """Derive rail partners from output ports, including inverted fanout."""
    peers = {}
    for inst, (_, pins) in graph["cells"].items():
        pairs = [("yt", "yf"), ("one", "zero")]
        pairs.extend((key, "f"+key[1:]) for key in pins if re.fullmatch("t[0-9]+", key))
        for a, b in pairs:
            if a in pins and b in pins and graph["nets"][pins[a]][inst+":"+a] == "output":
                peers[pins[a]], peers[pins[b]] = pins[b], pins[a]
    leaves = {name for name, _ in graph["branches"].values()}
    result = {}
    for name, pins in graph["nets"].items():
        if len(pins) < 2:
            continue
        driver, = (p for p, role in pins.items() if role == "output")
        sinks = sorted(pins.keys()-{driver})
        if any(pin in graph["ports"] for pin in pins):
            kind = "port"
        elif name in peers:
            kind = "data"
        elif name in leaves:
            kind = "leaf"
        else:
            kind = "timing"
        result[name] = {"class":kind, "driver":driver, "sinks":sinks}
    return result, peers


def measure(layout, row, boxes, pitch, model, die):
    """Estimate signal wire only. MOS input capacitance belongs to the cells."""
    vertices, edges = grid.expand(boxes, pitch, die)
    _, paths, steps, profile = guide.trace(layout, row, boxes, pitch)

    def dot(a, b):
        return round(sum(x*y for x,y in zip(a,b,strict=True)), 6)

    vias = sum((x, y, z+1) in vertices for x, y, z in vertices)
    return dict(steps=steps, vias=vias, cap_ff=dot(profile, model["profile_ff"]),
                max_ohm=max(dot(path, model["resistance_ohm"]) for path in paths.values()))


def crowding(edges, free, old):
    """Count full and nearly full tracks after reserving this route."""
    remaining = [free[e]+int(e in old)-1 for e in edges]
    return (sum(v <= 0 for v in remaining), sum(v <= 1 for v in remaining))


def acceptable(before, after, peer, old_pressure, new_pressure):
    """A shorter guide cannot trade away sink resistance or differential load."""
    if (after["steps"] > before["steps"] or after["vias"] > before["vias"]+2 or
            after["cap_ff"] > before["cap_ff"] or after["max_ohm"] > before["max_ohm"] or
            any(new > old for new, old in zip(new_pressure, old_pressure))):
        return False
    if peer and abs(after["cap_ff"]-peer["cap_ff"]) > abs(before["cap_ff"]-peer["cap_ff"]):
        return False
    if after["steps"] < before["steps"]:
        return True
    # A layer change at the same length needs a meaningful resistance or
    # congestion benefit and cannot add vias.
    return after["vias"] <= before["vias"] and (new_pressure < old_pressure or
            (before["max_ohm"] > 0 and after["max_ohm"] <= .95*before["max_ohm"]))


def alternatives(pins, root, free, old):
    if len(pins) <= 3:
        meeting = grid.tree(pins, free, old)
        if meeting:
            yield meeting
    yield from grid.leaf_trees(pins, root, free, old)


def rank(layout, rows, peers, guides, pitch, free, die, macros, model):
    metrics, candidates, skipped = {}, [], Counter()
    for name, row in rows.items():
        if row["class"] == "port":
            skipped["port"] += 1
            continue
        boxes = guides[name]
        if any(z < 2 for a,b,c,d,z in boxes):
            skipped["lower_metal"] += 1
            continue
        metrics[name] = measure(layout, row, boxes, pitch, model, die)
    for name, rc in metrics.items():
        row = rows[name]
        vertices, old = grid.expand(guides[name], pitch, die)
        peer = peers.get(name)
        if peer and peer not in metrics:
            skipped["missing_partner"] += 1
            continue
        if len(old) < 2:
            skipped["local"] += 1
            continue
        keys = [row["driver"], *row["sinks"]]
        access = [grid.access_cells(layout, pin, vertices, pitch, macros) for pin in keys]
        if not all(access):
            skipped["unresolved_access"] += 1
            continue
        pins = set.union(*access)
        xs, ys, _ = zip(*pins)
        size = (max(xs)-min(xs)+5)*(max(ys)-min(ys)+5)
        if len(pins) < 2 or len(pins) > PIN_CELLS or size > GRID_CELLS:
            skipped["search_size"] += 1
            continue
        excess = len(old) - hpwl([(x,y) for x,y,_ in pins])
        imbalance = max(0, rc["cap_ff"]-metrics[peer]["cap_ff"]) if peer else 0
        pressure = crowding(old, free, old)
        # Multiplying by the worst-path resistance gives a wire delay proxy.
        # Long detours and heavily occupied tracks get first choice of capacity.
        score = (excess, *pressure, round((rc["cap_ff"]+imbalance)*rc["max_ohm"], 6))
        candidates.append((score, name, pins, min(access[0]), old))
    candidates.sort(key=lambda row:(tuple(-v for v in row[0]), row[1]))
    skipped["search_budget"] += max(0, len(candidates)-SEARCHES)
    return metrics, candidates[:SEARCHES], dict(sorted(skipped.items()))


def repair(layout, guides, pitch, free, die, macros, model):
    rows, peers = classes(layout.graph)
    if rows.keys() != guides.keys():
        raise ValueError("global guides differ from the loaded net inventory")
    if tuple(max(p[i] for p in free)+1 for i in (0,1)) != tuple(w//pitch for w in die):
        raise ValueError("die and capacity grid differ")
    metrics, candidates, skipped = rank(layout, rows, peers, guides, pitch, free, die, macros, model)
    revised = guides.copy()
    changes = {}
    for score, name, pins, root, old in candidates:
        row = rows[name]
        peer = peers.get(name)
        before = metrics[name]
        pressure = crowding(old, free, old)
        best = None
        for points, edges in alternatives(pins, root, free, old):
            if not pins <= points or any(free[e] < 1 for e in edges-old):
                raise ValueError("proposal lost pin access or exceeded capacity")
            if len(edges) > len(old):
                continue
            boxes = grid.strips(points, edges, pitch)
            # The last grid cell includes the sub-pitch sliver at the die edge.
            boxes = [(a,b,die[0] if c == die[0]//pitch*pitch else c,
                      die[1] if d == die[1]//pitch*pitch else d,z) for a,b,c,d,z in boxes]
            after = measure(layout, row, boxes, pitch, model, die)
            next_pressure = crowding(edges, free, old)
            if not acceptable(before, after, metrics.get(peer), pressure, next_pressure):
                continue
            key = (after["steps"], after["max_ohm"], *next_pressure, after["vias"], boxes)
            if best is None or key < best[0]:
                best = key, boxes, edges, after, next_pressure
        if best is None:
            continue
        _, revised[name], new, metrics[name], after_pressure = best
        for edge in new-old:
            free[edge] -= 1
        for edge in old-new:
            free[edge] += 1
        changes[name] = dict(family=row["class"], sinks=len(row["sinks"]), partner=peer,
                             prior_excess=score[0], before=before, after=metrics[name],
                             pressure_before=list(pressure), pressure_after=list(after_pressure))
    return revised, dict(nets=len(rows), eligible=len(metrics), skipped=skipped,
                         examined=[c[1] for c in candidates], changed=changes)


def run(folder, verify_only=False):
    folder = Path(folder)
    raw = (folder/"route.guide").read_text()
    guides = grid.parse(raw)
    if grid.serialize(guides) != raw:
        raise ValueError("guide parse did not round trip")
    pitch, free = grid.capacity((folder/"capacity.tsv").read_text())
    macros = dict(re.findall(r"^MACRO (\w+)\s+(.*?)^END \1$",
                             (folder/"cells.lef").read_text(), re.S | re.M))
    revised, info = repair(Placement(folder), guides, pitch, free, grid.die_size(folder),
                           macros, json.loads(guide.DEFAULT.read_text()))
    text = grid.serialize(revised)
    info.update(pitch_nm=pitch, sha256={name:digest(folder/name) for name in FILES})
    info["sha256"][guide.DEFAULT.name] = digest(guide.DEFAULT)
    record, saved = folder/"repairs.json", folder/"repaired.guide"
    if not verify_only:
        saved.write_text(text)
        record.write_text(json.dumps(info, indent=2)+"\n")
        return info
    imported = grid.parse((folder/"imported.guide").read_text())
    if (saved.read_text() != text or record.read_text() != json.dumps(info, indent=2)+"\n"
            or imported.keys() != revised.keys()
            or any(Counter(imported[n]) != Counter(revised[n]) for n in revised)):
        raise ValueError("repaired guide, import or source inputs changed")
    for name in ("guides.py", "guides.tcl", "repaired.guide", "repairs.json", "imported.guide"):
        info["sha256"][name] = digest(folder/name)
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
