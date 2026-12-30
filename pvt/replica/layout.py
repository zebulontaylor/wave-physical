"""Route a fixed oscillator in a fresh directory under the shared layout lock."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from pilot import HERE, ROOT, BUILD, fixed

PREFIX = "sky130_fd_sc_hd__"


def instances(style):
    """Use the same pin order as the extracted cell decks. Tie unused AND inputs high."""
    ports = {}
    for deck in ("oscillator", "monitor", "clock"):
        for line in (HERE.parent / f"cellrc/{deck}.spice").read_text().splitlines():
            if line.startswith(".subckt "):
                _, kind, *keys = line.split()
                ports[kind] = keys
    cells = {}
    for line in fixed(style):
        if not line.startswith("X"):
            continue
        inst, *nodes, kind = line.split()
        pins = dict(zip(ports[kind], nodes, strict=True))
        for key, value in dict(VGND="0", VNB="0", VPB="vdd", VPWR="vdd").items():
            if pins.pop(key) != value:
                raise ValueError(f"invalid power connections at {inst}")
        for key, net in pins.items():
            if net in ("vdd", "0"):
                name = f"tie_{inst[1:]}_{key}"
                cells[name] = ("conb_1", {"HI" if net == "vdd" else "LO": name + "_net"})
                pins[key] = name + "_net"
        cells["u_" + inst[1:]] = (kind, pins)
    return cells


def netlist(cells):
    ports = {"enable", "gate", "raw", "gated"}
    wires = sorted({wire for _, pins in cells.values() for wire in pins.values()} - ports)
    lines = ["module replica_ring(enable, gate, raw, gated);",
             "  input enable, gate;", "  output raw, gated;", f"  wire {', '.join(wires)};"]
    for name, (kind, pins) in cells.items():
        ports = ", ".join(f".{p}({n})" for p, n in pins.items())
        lines.append(f"  {PREFIX}{kind} {name} ({ports});")
    return "\n".join([*lines, "endmodule", ""])


def inspect(folder, style):
    cells = instances(style)
    if (folder / "ring.v").read_text() != netlist(cells):
        raise ValueError("ring netlist changed before routing")
    design = (folder / "routed.v").read_text()
    routed = {}
    for kind, name, body in re.findall(PREFIX + r"(\w+) (\w+) \(([^;]*)\);", design):
        pins = dict(re.findall(r"\.(\w+)\((\w+)\)", body))
        routed[name] = (kind, pins)
    if routed != cells:
        raise ValueError("routed oscillator connectivity changed")
    spef = (folder / "routed.spef").read_text()
    if '*C_UNIT 1 PF' not in spef or '"PIN_CAP NONE"' not in spef:
        raise ValueError("expected pF SPEF with no pin capacitances")
    ids = dict(re.findall(r"^\*(\d+) (\S+)$", spef, re.M))
    caps = {ids[idx]: 1000 * float(c) for idx, c in re.findall(r"^\*D_NET \*(\d+) (\S+)$", spef, re.M)}
    if caps.keys() != {wire for _, pins in cells.values() for wire in pins.values()}:
        raise ValueError(f"incomplete SPEF coverage {sorted(caps)}")
    log = (folder / "openroad.log").read_text()
    if "ROUTE routed=1 drc=0 antenna=0" not in log:
        raise ValueError("unverified routing")
    area, = re.findall(r"Design area ([0-9.]+) um", log)
    hashes = {n: sha256((folder / n).read_bytes()).hexdigest()
              for n in ("ring.v", "layout.tcl", "routed.v", "routed.spef", "routed.def")}
    return dict(style=style, cells=len(cells), area_um2=float(area), caps_ff=caps, sha256=hashes)


def route(folder, style):
    folder.mkdir(parents=True)
    (folder / "ring.v").write_text(netlist(instances(style)))
    shutil.copyfile(HERE / "layout.tcl", folder / "layout.tcl")
    command = ["flock", ROOT / "build/route.lock", os.getenv("OPENROAD", "openroad"),
               "-no_init", "-threads", "1", "-exit", "layout.tcl"]
    print(f"Routing in {folder}", flush=True)
    with (folder / "openroad.log").open("w") as out:
        subprocess.run(command, cwd=folder, stdout=out, stderr=subprocess.STDOUT, check=True)
    result = inspect(folder, style)
    (folder / "layout.json").write_text(json.dumps(result, indent=2) + "\n")
    print(result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", help="fresh name under build/pvt/replica")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_-]*", args.trial):
        parser.error("invalid layout name")
    route(BUILD / args.trial, "fixed")
