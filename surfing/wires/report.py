"""Check all signal pins in the SPEF and reduce the wires to SPICE loads."""

import argparse
from collections import defaultdict
from hashlib import sha256
import heapq
import json
import math
from pathlib import Path
import re
from statistics import median


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def distribution(values):
    values = sorted(values)
    return dict(n=len(values), mean=round(sum(values)/len(values), 5),
                median=round(median(values), 5), p95=round(values[math.ceil(.95*len(values))-1], 5),
                maximum=round(max(values), 5))


def resistance(edges, source, sinks):
    """Report each shortest driver-to-sink path, including via resistance."""
    graph = defaultdict(list)
    for a, b, r in edges:
        if not math.isfinite(r) or r < 0:
            raise ValueError(f"invalid wire resistance {r}")
        graph[a].append((b, r))
        graph[b].append((a, r))
    queue = [(0., source)]
    seen = {}
    while queue:
        cost, node = heapq.heappop(queue)
        if node not in seen:
            seen[node] = cost
            for nxt, r in graph[node]:
                if nxt not in seen:
                    heapq.heappush(queue, (cost+r, nxt))
    if graph.keys()-seen.keys() or sinks-seen.keys():
        raise ValueError(f"incomplete resistance network from {source}")
    return {p: round(seen[p], 6) for p in sorted(sinks)}


def extract(spef, nets):
    """Verify the exact instance pins, port names and SPEF units before reduction."""
    head, *sections = spef.split("\n*D_NET ")
    for item in ("*C_UNIT 1 PF", "*R_UNIT 1 OHM", "*DELIMITER :", '"PIN_CAP NONE"'):
        if item not in head:
            raise ValueError(f"expected {item}")
    names = dict(re.findall(r"^(\*\d+) (\w+)$", head, re.M))

    def resolve(token):
        prefix, sep, suffix = token.partition(":")
        return names.get(prefix, prefix)+sep+suffix

    rc = {}
    sink_r = {}
    expected = {net for net, pins in nets.items() if len(pins) > 1}
    for section in sections:
        start, *rows = section.strip().splitlines()
        sym, cap = start.split()
        name = resolve(sym)
        if name not in expected or name in rc:
            raise ValueError(f"unexpected net {name}")
        total = 1e3 * float(cap)
        actual = {}
        section_type = None
        edges = []
        ground = coupled = 0.
        for row in rows:
            fields = row.split()
            if not fields:
                continue
            if fields[0] in ("*CONN", "*CAP", "*RES", "*END"):
                section_type = fields[0]
            elif section_type == "*CONN":
                pin = resolve(fields[1])
                if pin in actual or fields[0] not in ("*I", "*P") or fields[2] not in ("I", "O"):
                    raise ValueError(f"unexpected pin {pin} on {name}")
                # A top-level input drives the on-chip wire.
                drives = (fields[0] == "*P") == (fields[2] == "I")
                actual[pin] = "output" if drives else "input"
            elif section_type == "*RES":
                _, a, b, val = fields
                edges.append((a, b, float(val)))
            elif section_type == "*CAP":
                val = 1000 * float(fields[-1])
                if val < 0 or not math.isfinite(val) or len(fields) not in (3, 4):
                    raise ValueError(f"{name}: invalid SPEF capacitor")
                if len(fields) == 3:
                    ground += val
                else:
                    coupled += val
        if actual != nets[name]:
            raise ValueError(f"{name}: pin mismatch {actual} vs {nets[name]}")
        if not math.isclose(total, ground+coupled, rel_tol=.0001, abs_tol=1e-5) or total <= 0:
            raise ValueError(f"{name}: invalid capacitance {total}, {ground}, {coupled}")
        source, = (p for p, d in nets[name].items() if d == "output")
        r = resistance([(resolve(a), resolve(b), v) for a,b,v in edges], source, actual.keys()-{source})
        rc[name] = dict(cap_ff=round(total,6), max_res_ohm=max(r.values()),
                        ground_ff=round(ground,6), coupling_ff=round(coupled,6))
        sink_r.update(r)
    if expected != rc.keys():
        raise ValueError(f"missing nets {sorted(expected-rc.keys())[:10]}")
    return rc, sink_r


def branches(mapping, rc, paths):
    """Conserve a tree net's total C while retaining each branch's path R."""
    groups = defaultdict(list)
    for dst, (src, pin) in mapping.items():
        groups[src].append((dst, pin))
    result = {}
    for src, loads in groups.items():
        cap = rc[src]["cap_ff"]/len(loads)
        for dst, pin in loads:
            result[dst] = dict(source=src, cap_ff=round(cap, 8), max_res_ohm=paths[pin])
    return result


def group(name):
    for pattern, label in [(r"[tn]\d+", "data"), (r"b\d+_(?:neg|clk)\d+", "spine"),
                           (r"xb\d+_\d+_(?:mid|end)", "stretch"),
                           (r"b\d+_\d+", "tap"), (r"p\d+_\d+_b\d+", "branch"),
                           (r"p\d+_\d+_l\d+", "leaf"), (r"d\d+", "input"),
                           (r"q\d+", "output"), (r"clk|clear", "control"),
                           (r"ext\d+", "external_input"), (r"out\d+", "external_output"),
                           (r"(?:lat|mid|neg)\d+", "predriver"), (r"lc\d+", "launch_clock"),
                           (r"(?:k\d+_)?sp\d+(?:_[01])?|spine\d*", "spine_driver"),
                           (r"(?:k[0-3]_)?cap(?:root\d+|pa|z\d+|\d+_\d+b?)", "capture_clock")]:
        if re.fullmatch(pattern, name):
            return label
    raise ValueError(f"unknown net class {name}")


def summarize(path):
    graph = json.loads((path / "graph.json").read_text())
    log = (path / "openroad.log").read_text()
    checks = re.findall(r"^ROUTE routed=(\d+) drc=(\d+)$", log, re.M)
    if checks != [("1", "0")] or "[ERROR" in log:
        raise ValueError("expected a complete route and zero router violations")
    rows = re.findall(r"^ROW \S+ unithddbl .* DO (\d+) BY 1 STEP 460 0 ;$",
                      (path / "placed.def").read_text(), re.M)
    core = sum(int(count)*.46*5.44 for count in rows)
    singles = re.findall(r"^ROW \S+ unithd .* DO (\d+) BY 1 STEP 460 0 ;$",
                         (path / "placed.def").read_text(), re.M)
    core += sum(int(count)*.46*2.72 for count in singles)
    if not core or graph["cell_area_um2"] > core:
        raise ValueError("invalid row area")
    rc, paths = extract((path / "routed.spef").read_text(), graph["nets"])
    aliases = branches(graph["branches"], rc, paths)
    result = {k:graph[k] for k in ("counts","widths","core_um","target_utilization",
                                  "cell_area_um2","deck_sha256","layout_sha256",
                                  "support_sha256","alternate_sha256","topology",
                                  "by_output","design","wn","localize",
                                  "pair_taps","shorten","source_placement_sha256","boost",
                                  "refit_from_sha256","straps_sha256","sizing_sha256",
                                  "tx_drive","tx_sha256","stretch_taps","data_drive",
                                  "data_rc_sha256","data_sha256") if k in graph}
    result.update(openroad=log.splitlines()[0].strip(), placed_core_area_um2=round(core,4),
                  routed=True, router_violations=0,
                  routed_nets=len(rc), unloaded_nets=len(graph["nets"])-len(rc),
                  physical_cells=len(graph["cells"]), sink_pins=len(paths), tree_branches=len(aliases))
    detailed = log.split("ROUTE routed=1 drc=0", 1)[1]
    result["wire_length_um"] = {layer:float(length) for layer,length in
                                re.findall(r"^(met\d+) +([\d.]+)um +\d+%", detailed, re.M)}
    if not result["wire_length_um"]:
        raise ValueError("missing detailed wire lengths")
    if (path / "routing_reserve").is_file():
        result["routing_reserve"] = float((path / "routing_reserve").read_text())
    result["statistics"] = {}
    groups = defaultdict(list)
    for name, values in rc.items():
        groups[group(name)].append(values)
    for label, rows in sorted(groups.items()):
        result["statistics"][label] = {key:distribution([r[key] for r in rows])
                                      for key in ("cap_ff","max_res_ohm","coupling_ff")}
    for name, content in (("rc.json",rc), ("branches.json",aliases), ("sink_r.json",paths)):
        (path / name).write_text(json.dumps(content, sort_keys=True)+"\n")
    result["sha256"] = {f:digest(path/f) for f in (
        "graph.v","graph.json","logic.lib","cells.lef","route.tcl","floorplan.tcl",
        "placed.def","routed.spef","routed.def","openroad.log","rc.json","branches.json","sink_r.json")}
    for f in ("placement.tcl", "spines.tcl", "layout.lef", "support.lef", "alternate.lef",
              "source.spice", "inputs.json", "gains.json", "straps.lef", "via_in_pin",
              "tx.lef", "tx_plan.json", "data.lef", "clearance.py", "clearance.json",
              "routing_reserve"):
        if (path / f).is_file():
            result["sha256"][f] = digest(path / f)
    (path / "results.json").write_text(json.dumps(result, indent=2)+"\n")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    summary = summarize(parser.parse_args().build)
    for kind, values in summary["statistics"].items():
        print(kind, values["cap_ff"])
