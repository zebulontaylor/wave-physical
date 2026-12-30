"""Check ordinary register paths and area breakdown for ws4_array."""
import argparse
from collections import Counter, defaultdict
import json
import math
import os
from pathlib import Path
import re
import subprocess

from scripts.pulse import check_pulses
from .build import HERE, LIB, RTL, digest, run


def area(folder):
    by_group = defaultdict(float)
    cells = {}
    for row in (folder / "cells.tsv").read_text().splitlines():
        name, kind, um2 = row.split()
        kind = kind.removeprefix("sky130_fd_sc_hd__")
        if kind == "tapvpwrvgnd_1":
            continue
        if name in cells or not float(um2) > 0:
            raise ValueError(f"bad area row: {row}")
        cells[name] = kind
        if name.startswith("clk"):
            group = "clock_tree"
        elif kind.startswith("dfxtp_"):
            group = "midpoint_ffs" if name.startswith("col") else "shell_registers"
        elif kind == "pulse_relay":
            group = "relays"
        elif kind == "clkbuf_4" and name.startswith("col"):
            group = "pulse_trees"
        elif ("gdelay_" in name or kind.startswith(("clkdly", "dlygate"))) and name.startswith("col"):
            group = "delay_cells"
        elif name.startswith("col"):
            group = "dot_logic"
        else:
            group = "shell_logic"
        by_group[group] += float(um2)
    log = (folder / "openroad.log").read_text()
    if ("ROUTE routed=1 drc=0 antenna=0" not in log or "[ERROR" in log or
            not all(f"All shapes on net {rail} are connected" in log for rail in ("VDD", "VSS"))):
        raise ValueError("unclean or incomplete route")
    core, = re.findall(r"^Core area ([0-9.]+)$", log, re.M)
    physical = dict(cell_um2=round(sum(by_group.values()), 5), core_um2=float(core),
                    groups_um2={k: round(v, 5) for k, v in sorted(by_group.items())},
                    cells=len(cells), counts=dict(sorted(Counter(cells.values()).items())),
                    routed=True, drc=0, antennas=0)
    return physical, cells


def limits(folder, flops, captures):
    coverage = defaultdict(set)
    paths = defaultdict(list)
    for line in (folder / "paths.tsv").read_text().splitlines():
        group, sense, edge, start, end, slack = line.split()
        if not math.isfinite(float(slack)):
            raise ValueError(f"invalid path: {line}")
        coverage[sense, edge].add(end)
        paths[group, sense].append((float(slack), start, end, edge))
    target = {name + "/D" for name in flops} - captures
    for sense in ("min", "max"):
        for edge in ("rise", "fall"):
            diff = coverage[sense, edge] ^ target
            if diff:
                raise ValueError(f"{sense} {edge} endpoint mismatch: {sorted(diff)[:5]}")
    details = {}
    for group in ("ff", "input"):
        for sense in ("max", "min"):
            slack, start, end, edge = min(paths[group, sense])
            row = dict(start=start, end=end, edge=edge, slack_at_10ns_ps=round(slack, 4))
            if (group, sense) == ("ff", "min"):
                if slack < 0:
                    raise ValueError(f"register hold violation: {row}")
            else:
                factor = 2 if group == "input" else 1
                row["min_period_ps"] = math.ceil(10000 - factor * slack)
            details[f"{group}_{sense}"] = row
    width = check_pulses(folder / "clock_width.rpt", {f"{f}/CLK" for f in flops}, 20)
    minimum = max(width["min_period_ps"], *(row.get("min_period_ps", 0) for row in details.values()))
    caps = [float(line.split()[1]) for line in (folder / "clock_caps.tsv").read_text().splitlines()]
    if not caps:
        raise ValueError("missing clock tree load")
    return dict(min_period_ps=minimum, paths=details, pulse_width=width,
                clock_load_ff=round(sum(caps), 4), ff_endpoints=len(target),
                pulse_endpoints=len(captures), uncertainty_ps=20)


def measure(folder):
    lib = Path(os.environ["SKY130HD"]).resolve() / LIB
    meta = json.loads((folder / "meta.json").read_text())
    physical, cells = area(folder)
    flops = {name for name, kind in cells.items() if kind.startswith("dfxtp_")}
    run(folder, ["sta", "-no_init", "-exit", str(HERE / "timing.tcl")], "timing.log", LIB=str(lib))
    if "Warning:" in (folder / "timing.log").read_text():
        raise ValueError(f"inspect {folder}/timing.log")
    lines = (folder / "annotation.rpt").read_text().splitlines()
    if (len(lines) < 2 or lines[0] != f"Found {len(lines)-2} unannotated drivers."
            or lines[-1] != "Found 0 partially unannotated drivers."
            or any(not re.fullmatch(r"clkload\d+/[XY]", d.strip()) for d in lines[1:-1])):
        raise ValueError("incomplete annotation")
    for name in ("limits.rpt", "min_period.rpt"):
        if (folder / name).read_text().strip():
            raise ValueError(f"inspect {folder / name}")
    captures = set((folder / "pulse_receivers.txt").read_text().split())
    if len(captures) != (40 if meta["variant"] == "surf" else 0):
        raise ValueError(f"wrong number of pulse receivers: {len(captures)}")
    static = limits(folder, flops, captures)
    module = json.loads((folder / "full.json").read_text())["modules"]["ws4_array"]
    names = {parts[2]: parts[1] for line in (folder / "names.ys").read_text().splitlines()
             if (parts := line.split())[0] == "rename" and not parts[1].startswith("-")}
    critical = static["paths"]["ff_max"]
    for label in ("start", "end"):
        inst = critical[label].split("/")[0]
        if inst in names:
            driver = names[inst]
            bit, = module["cells"][driver]["connections"]["Q"]
            critical[label + "_q"] = sorted(k for k, net in module["netnames"].items()
                                            if bit in net["bits"] and not net["hide_name"])
    versions = {"openroad": (folder / "openroad.log").read_text().splitlines()[0].strip(),
                "sta": subprocess.check_output(["sta", "-version"], text=True).strip(),
                "yosys": subprocess.check_output(["yosys", "-V"], text=True).strip()}
    files = [lib, RTL / "ws4_array.sv",
             *(folder / name for name in ("mapped.v", "cells.tsv", "routed.v",
                                          "routed.spef", "relay.lib", "paths.tsv"))]
    if "groups_per_side" in meta:
        # Flattened mesh gates and shell gates share the same name space.
        groups = physical["groups_um2"]
        groups["logic"] = groups.pop("shell_logic")
        groups["registers"] = groups.pop("shell_registers")
    else:
        files.append(folder / "region.v")
    summary = dict(**meta, area=physical, static=static, tools=versions,
                   sha256={p.name: digest(p) for p in files})
    (folder / "timing.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(f"{folder.name}: cell={physical['cell_um2']:.1f} um^2, static_min={static['min_period_ps']} ps "
          f"(ff_max={static['paths']['ff_max']['min_period_ps']} ps, "
          f"in_min={static['paths']['input_min']['min_period_ps']} ps, "
          f"clk_pw={static['pulse_width']['min_period_ps']} ps)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", nargs="+", type=Path)
    for folder in parser.parse_args().folders:
        measure(folder.resolve())
