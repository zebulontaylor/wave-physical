"""Compare four placement/guide policies on the same circuit and power grid."""

import argparse
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timedelta
import json
from pathlib import Path
import re

from . import execute, recovery
from .planner import Recipe
from surfing.wires.report import digest, group


POLICIES = {"base": "", "guides": "_guides", "placement": "_place", "both": "_both"}
FROZEN = ("graph.v", "graph.json", "source.spice", "cells.lef", "floorplan.tcl",
          "logic.lib", "routing_reserve", *execute.PLATFORM)


def read(path):
    return json.loads(path.read_text())


def workload(folder):
    """Count abutting row groups and record OpenROAD's pin-access timer separately."""
    graph = read(folder/"graph.json")
    data = (folder/"placed.def").read_text()
    records = re.findall(r"^\s*- (\w+) (\w+) \+ (?:FIXED|PLACED) \( (\d+) (\d+) \)", data, re.M)
    if len(records) != len(graph["cells"]):
        raise ValueError("unexpected component placement format")
    sites = graph["widths"]
    runs = []
    edge = None
    for _, kind, x, y in sorted(records, key=lambda record: (int(record[3]), int(record[2]))):
        if (int(x), int(y)) != edge:
            runs.append(0)
        runs[-1] += 1
        edge = int(x)+460*sites[kind], int(y)
    result = dict(cells=len(records), abutting_pairs=len(records)-len(runs), longest_run=max(runs))
    log = (folder/"openroad.log").read_text(errors="replace")
    first = re.search(r"DRT-0267\].*elapsed time = (\d+):(\d+):(\d+)", log)
    if first and "Start pin access." in log[:first.start()]:
        h, m, s = map(int, first.groups())
        result["pin_access_seconds"] = h*3600 + m*60 + s
    return result


def sample(folder):
    files = read(folder/"inputs.json")
    report = execute.metrics(folder)
    result = dict(placement_sha256=files["placement.tcl"], script_sha256=files["route.tcl"],
                  log_sha256=digest(folder/"openroad.log"), **report)
    if (folder/"placed.def").exists():
        result["workload"] = workload(folder)
    if (folder/"execution.json").exists():
        state = read(folder/"execution.json")
        result.update({k: state[k] for k in ("status", "phase", "exit_code", "queue_seconds",
                                             "openroad_seconds", "guides", "started_utc",
                                             "acquired_utc", "released_utc") if k in state})
        if result["status"] == "failed":
            result["failure_type"] = state["failure_type"]
            return result
        execute.verify(folder)
    else:
        # The original baselines have the same Tcl but lack supervisor timings.
        result.update(status="passed", legacy_launcher=True, guides=False)
    measured = read(folder/"audit.json")
    if (not measured["routed"] or measured["router_violations"] or report["marker_count"]
            or measured["results_sha256"] != digest(folder/"results.json")):
        raise ValueError(f"incomplete route {folder.name}")
    for name in ("graph.v", "graph.json", "routed.def", "routed.spef", "openroad.log"):
        if digest(folder/name) != measured["sha256"][name]:
            raise ValueError(f"modified {name} in {folder.name}")
    log = (folder/"openroad.log").read_text()
    drt = re.findall(r"DRT-0267\].*elapsed time = (\d+):(\d+):(\d+)", log)
    if drt:
        h, m, s = map(int, drt[-1])
        result["detailed_route_seconds"] = 3600*h + 60*m + s
    result.update(audit_sha256=digest(folder/"audit.json"), spef_sha256=digest(folder/"routed.spef"),
                  routed_nets=measured["routed_nets"], sink_pins=measured["sink_pins"],
                  max_data_cap_ff=measured["statistics"]["data"]["cap_ff"]["maximum"],
                  wire_um=round(sum(measured["wire_length_um"].values()), 3))
    return result


def comparison(folder, name):
    """Pair by input hashes, even on runs where routing did not close."""
    trials = {}
    frozen = None
    for policy, suffix in POLICIES.items():
        path = folder/(name+suffix)
        inputs = read(path/"inputs.json")
        hashes = {k: inputs[k] for k in FROZEN}
        if frozen is not None and frozen != hashes:
            raise ValueError(f"changed netlist, floorplan, library or PDK in {path.name}")
        frozen = hashes
        trial = trials[policy] = sample(path)
        if trial["guides"] != (policy in ("guides", "both")):
            raise ValueError(f"guide-policy mismatch in {path.name}")
    for a, b, item in [("base", "guides", "placement"), ("placement", "both", "placement"),
                       ("base", "placement", "script"), ("guides", "both", "script")]:
        key = item+"_sha256"
        if trials[a][key] != trials[b][key]:
            raise ValueError(f"{name} changed {item} between {a} and {b}")
    return dict(frozen_sha256=frozen, trials=trials)


def hotspots(path, metrics, pitch=20):
    """Locate congestion on a fixed micrometre grid without storing net-specific rules."""
    marker = metrics.get("marker_file")
    if not marker or not metrics.get("marker_count"):
        return {}
    text = (path/marker).read_text()
    graph = read(path/"graph.json")
    classes, layer_types, bins = Counter(), Counter(), Counter()
    for body in text.split("violation type: ")[1:]:
        rule = body.splitlines()[0]
        roles = []
        for net in re.findall(r"\bnet:(\w+)", body):
            if net.lower() in {"vdd", "vss", "vpwr", "vgnd"}:
                roles.append("power")
            elif net not in graph["nets"]:
                roles.append("other")
            else:
                try:
                    roles.append(group(net))
                except ValueError:
                    roles.append("other")
        roles.extend("cell" for _ in re.finditer(r"\binst:\w+", body))
        classes["/".join(sorted(roles)) or "other"] += 1
        if layer := re.search(r"on Layer (\w+)", body):
            layer_types[f"{layer[1]} {rule}"] += 1
        if xy := re.search(r"bbox = \((-?\d+(?:\.\d+)?),\s*(-?\d+(?:\.\d+)?)\)", body):
            bins[tuple(int(float(v)//pitch)*pitch for v in xy.groups())] += 1
    return dict(terminals=classes, rules=layer_types, pitch_um=pitch,
                bins=[dict(x_um=x, y_um=y, count=n) for (x,y), n in bins.most_common(10)])


def trace(path):
    """Audit a finished multi-attempt run, including attempts that never reached extraction."""
    history = read(path/"attempts.json")
    rows = history["attempts"]
    if history["status"] not in ("failed", "routed") or not 0 < len(rows) <= history["budget"]:
        raise ValueError("expected a completed run with a recorded retry policy")
    if history["status"] == "routed":
        recovery.verify(path)
    initial = Recipe(**rows[0]["recipe"])
    result = dict(status=history["status"], budget=history["budget"], attempts=[])
    for i, step in enumerate(rows):
        final = i+1 == len(rows)
        success = final and history["status"] == "routed"
        folder = path if success else path/"attempts"/str(i+1)/path.name
        if (step["directory"] != str(folder.relative_to(path))
                or step["recipe"] != asdict(recovery.step(initial, i))
                or step["sha256"] != recovery._hashes(folder)):
            raise ValueError(f"attempt {i+1} artifacts or placement settings changed")
        if not success:
            eligible = step["failure"] == "NoFit" or execute.retryable(folder)
            if step["retryable"] != eligible or (not final and not eligible):
                raise ValueError(f"invalid retry after attempt {i+1}")
        record = dict(recipe=step["recipe"], sha256=step["sha256"],
                      status="passed" if success else "failed")
        if not success:
            record.update(failure_type=step["failure"], retryable=step["retryable"])
        if (folder/"preflight.json").exists():
            plan = read(folder/"preflight.json")
            record["placement"] = {k: plan[k] for k in ("physical_cells", "rows", "sites_per_row",
                                   "cell_area_um2", "placed_core_area_um2", "utilization")}
        if (folder/"execution.json").exists():
            state = read(folder/"execution.json")
            if state["status"] != record["status"] or state["metrics"] != execute.metrics(folder):
                raise ValueError(f"execution or routing records differ for attempt {i+1}")
            for field in ("started_utc", "acquired_utc", "released_utc", "queue_seconds",
                          "openroad_seconds", "timeout_seconds", "phase", "exit_code", "metrics",
                          "screen", "detour_limit_ff", "drt_iterations"):
                if field in state:
                    record[field] = state[field]
            if state["metrics"].get("marker_count"):
                record["hotspots"] = hotspots(folder, state["metrics"])
            if (folder/"placed.def").exists():
                record["workload"] = workload(folder)
        if success:
            execute.verify(folder)
            audit = read(folder/"audit.json")
            if digest(folder/"routed.spef") != audit["sha256"]["routed.spef"]:
                raise ValueError("changed final SPEF")
            record.update(spef_sha256=audit["sha256"]["routed.spef"],
                          routed_nets=audit["routed_nets"], sink_pins=audit["sink_pins"])
        result["attempts"].append(record)
    return result


def progress(path):
    """Read the latest observable solver state without acquiring the physical lock."""
    path = Path(path)
    if not path.is_dir():
        raise FileNotFoundError(path)
    folder = path
    result = dict(attempt=1, phase="prepare", verified=False)
    if (path/"attempts.json").is_file():
        history = read(path/"attempts.json")
        result.update(attempt=len(history["attempts"]), budget=history["budget"],
                      recovery=history["status"])
        if not history["attempts"]:
            return result
        item = history["attempts"][-1]
        result["recipe"] = item["recipe"]
        folder = path/"attempts"/str(result["attempt"])/path.name
        if item["directory"] == "." or (path/"execution.json").exists():
            folder = path
    if not (folder/"execution.json").exists():
        if result.get("recovery") == "failed":
            result.update(status="failed", failure_type=item["failure"])
        elif (folder/"preflight.json").exists():
            result["phase"] = "prepared"
        return result
    state = read(folder/"execution.json")
    for key in ("started_utc", "acquired_utc", "released_utc", "queue_seconds", "openroad_seconds",
                "timeout_seconds", "status", "phase", "failure_type", "screen", "detour_limit_ff",
                "drt_iterations"):
        if key in state:
            result[key] = state[key]
    if state["phase"] == "openroad" and "acquired_utc" in state and "released_utc" not in state:
        acquired = datetime.fromisoformat(state["acquired_utc"])
        result["solver_deadline_utc"] = (acquired+timedelta(seconds=state["timeout_seconds"])).isoformat()
    if (folder/"openroad.log").exists():
        log = (folder/"openroad.log").read_text(errors="replace")
        stages = [("Start pin access.", "pin_access"), ("[INFO GRT-", "global_route"),
                  ("DETOURS flagged=", "detour_screen"),
                  ("Start track assignment.", "track_assignment"), ("DRT-0195]", "detailed_route"),
                  ("ROUTE routed=", "route_check"), ("[INFO RCX-", "extraction")]
        # GRT also logs messages before pin access. Use the most recent stage marker.
        pos, stage = max((log.rfind(token), label) for token, label in stages)
        result["last_stage"] = stage if pos >= 0 else "setup"
        flags = re.findall(r"^DETOURS flagged=(\d+)$", log, re.M)
        if flags:
            result["flagged_guides"] = int(flags[-1])
        m = execute.metrics(folder)
        if m.get("final_congestion", {}).get("Total"):
            result["global_overflow"] = m["final_congestion"]["Total"]["overflow"]
        result["completed_pass_markers"] = m.get("drc_iterations", [])
        if m.get("marker_count") and (folder/"graph.json").is_file():
            result["marker_file"] = m["marker_file"]
            result["hotspots"] = hotspots(folder, m)
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("names", nargs="+")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--trace", action="store_true", help="check recovery logs for completed runs")
    mode.add_argument("--progress", action="store_true", help="observe active jobs without locking")
    args = p.parse_args()
    if args.trace or args.progress:
        inspect = trace if args.trace else progress
        records = {name: inspect(args.folder/name) for name in args.names}
    else:
        records = {name: comparison(args.folder, name) for name in args.names}
    print(json.dumps(records, sort_keys=True, indent=2))
