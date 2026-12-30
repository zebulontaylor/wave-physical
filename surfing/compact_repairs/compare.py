#!/usr/bin/env python3
"""Check a compact routing trial against its original guides and extracted loads."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_repairs import guides
from surfing.compact_rc.tile import rail
from surfing.compact_route.audit import audit
from surfing.grouping.group import Placement, hpwl
from surfing.wires.report import digest, distribution, group

GATE_140 = tuple(f"n{rail(i, 140)}" for i in range(4))


def segments(text):
    """Yield signal DEF path segments in nm. Exclude vias and area patches."""
    if "UNITS DISTANCE MICRONS 1000 ;" not in text:
        raise ValueError("expected nanometre DEF")
    body = text.split("\nNETS ")[1].split("\nEND NETS")[0]
    for net in body.split("\n    - ")[1:]:
        name = net.split()[0]
        for path in re.split(r"\n +(?:\+ ROUTED|NEW) ", net)[1:]:
            path = path.strip().removesuffix(";").strip()
            start = re.fullmatch(r"met[2-5] \( (\d+) (\d+)(?: \d+)? \) (.+)", path)
            if not start:
                raise ValueError(f"unsupported path on {name}: {path}")
            x, y, end = start.groups()
            if re.fullmatch(r"M[234]M[345]_PR\w*|RECT \( (?:-?\d+ ){4}\)", end):
                continue
            xy = re.fullmatch(r"\( (\*|\d+) (\*|\d+)(?: \d+)? \)", end)
            if not xy or "*" not in xy.groups():
                raise ValueError(f"unsupported segment on {name}: {end}")
            end = tuple(int(a if b == "*" else b) for a,b in zip((x,y),xy.groups()))
            yield name, (int(x),int(y)), end


def centerlines(text):
    lengths = Counter()
    for name, (a,b), (c,d) in segments(text):
        lengths[name] += abs(a-c) + abs(b-d)
    return lengths


def markers(path):
    """Preserve pass counts and distinguish a persistent net from duplicate markers."""
    log = (path/"openroad.log").read_text()
    counts = [int(v) for v in re.findall(r"\[INFO DRT-0199\] +Number of violations = (\d+)\.",log)]
    if not counts or counts[-1] or (path/"drc.rpt").read_text().strip():
        raise ValueError("expected a clean final pass")
    history = defaultdict(list)
    last = []
    hashes = {}
    for i, count in enumerate(counts[1:],1):
        report = path/f"drc.rpt-{i}.rpt"
        contents = report.read_text()
        rows = re.findall(r"^violation type: (.+)\n\s*srcs: (.+)\n\s*bbox = (.+)$",contents,re.M)
        if len(rows) != count or contents.count("violation type: ") != count:
            raise ValueError(f"pass {i} marker count differs from log")
        hashes[report.name] = digest(report)
        touched = set()
        for kind, sources, bbox in rows:
            names = re.findall(r"net:(\w+)", sources)
            touched.update(names)
        if rows:
            last = sorted({f"{kind} {sources} {bbox.split()[-1]}" for kind,sources,bbox in rows})
        for name in touched:
            history[name].append(i)
    return dict(counts=counts, last_nonempty_sources=last, sha256=hashes), history


def trial(path, names):
    meta = audit(path)
    layout = Placement(path)
    lengths = centerlines((path/"routed.def").read_text())
    rc = json.loads((path/"rc.json").read_text())
    if lengths.keys() != rc.keys():
        raise ValueError("routed DEF and loaded SPEF nets differ")
    drc, history = markers(path)
    rows = {}
    for name in sorted(names):
        span = hpwl([layout.pin(pin) for pin in layout.graph["nets"][name]])
        rows[name] = dict(pin_hpwl_um=span/1000, length_um=lengths[name]/1000,
                          drc_passes=history[name], **rc[name])
    return dict(name=path.name, openroad=meta["openroad"], nets=len(rc), pins=meta["sink_pins"],
                sha256={n:digest(path/n) for n in ("placed.def","route.guide","routed.def",
                                                   "routed.spef","openroad.log","inputs.json")},
                data=meta["rail_loads"], def_centerlines_um=sum(lengths.values())/1000,
                openroad_wire_um=round(sum(meta["wire_length_um"].values()),3),
                drc=drc, wires=rows)


def demand(original, imported, pitch, free, die=None):
    """Check the imported rectangles as a batch against the pre-edit track counts."""
    if original.keys() != imported.keys():
        raise ValueError("guide net inventory changed")
    delta = Counter()
    for key, boxes in original.items():
        # read_guides may reverse rectangle order within a net.
        if Counter(boxes) != Counter(imported[key]):
            delta.subtract(guides.expand(boxes, pitch, die)[1])
            delta.update(guides.expand(imported[key], pitch)[1])
    if any(count > free[edge] for edge, count in delta.items() if count > 0):
        raise ValueError("imported guides exceed available capacity")
    return dict(added_tracks=sum((+delta).values()), released_tracks=sum((-delta).values()),
                new_full_edges=sum(1 for edge, count in delta.items() if count > 0 and count == free[edge]))


def collateral(before, after, changed):
    """Report the largest wire load increases outside the edited guides."""
    if before.keys() != after.keys():
        raise ValueError("loaded net inventory changed")
    changes = defaultdict(dict)
    for key in sorted(before.keys() - set(changed)):
        delta = after[key]["cap_ff"] - before[key]["cap_ff"]
        changes[group(key)][key] = round(delta, 6)
    result = {}
    for kind, rows in changes.items():
        worst = max(rows, key=rows.get)
        result[kind] = dict(delta_ff=distribution(rows.values()), max_delta_net=worst,
                            original_ff=before[worst]["cap_ff"], revised_ff=after[worst]["cap_ff"])
    return result


def compare(source, revised):
    before = json.loads((source/"inputs.json").read_text())
    after = json.loads((revised/"inputs.json").read_text())
    for name in ("guides.py", "guides.tcl", "route.tcl"):
        before[name] = digest(revised/name)
    for name in ("leaf_guides", "edge_detours"):
        if (revised/name).is_file():
            before[name] = digest(revised/name)
    hook = "report_wire_length -global_route -summary\n"
    original = (source/"route.tcl").read_text()
    if (before != after or original.count(hook) != 1 or
            original.replace(hook, hook+"source guides.tcl\n") != (revised/"route.tcl").read_text()):
        raise ValueError("routing setup changed outside the guide hook")
    for filename in ("placed.def", "graph.json", "cells.lef", "source.spice", "route.guide"):
        if digest(source/filename) != digest(revised/filename):
            raise ValueError(f"different input {filename}")
    info = guides.run(revised, verify=True)
    if not info["changed"]:
        raise ValueError("no guide changed")
    pitch, free = guides.capacity((revised/"capacity.tsv").read_text())
    baseline = guides.parse((source/"route.guide").read_text())
    info["edge_demand"] = demand(baseline, guides.parse((revised/"imported.guide").read_text()),
                                 pitch, free, guides.die_size(revised))
    names = set(info["candidates"])
    if set(GATE_140) <= baseline.keys():
        names.update(GATE_140)
    result = dict(guides=info, original=trial(source,names), revised=trial(revised,names))
    if result["original"]["openroad"] != result["revised"]["openroad"]:
        raise ValueError("OpenROAD version changed")
    result["unchanged_guides"] = collateral(json.loads((source/"rc.json").read_text()),
                                            json.loads((revised/"rc.json").read_text()), info["changed"])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("revised", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.source,args.revised), indent=2))
