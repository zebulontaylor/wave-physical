"""Build a four-column M2 with a registered compressor front end."""
import argparse
from graphlib import TopologicalSorter
from hashlib import sha256
import json
import os
from pathlib import Path
import re

from ws4.build import LIB, check_pipe_ages, emit_pipe_region
from ws4_m2 import build, build_array


def compressor():
    """Keep the first two cuts registered. The last cut drives E0 latches."""
    src, _, _ = emit_pipe_region(4)
    # The delay plan names individual pins in this scheduled graph.
    if sha256(src.encode()).hexdigest() != "d732057e7d38f2d75b1ea32318c4e1669ec0c985d723ba8d69c657bd4002abc3":
        raise ValueError("The pipe4 cut changed. Recompute the fast M2 branch delays.")
    check_pipe_ages(src, 4)
    gates = {}
    driver = {}
    for kind, name, body in re.findall(r"sky130_fd_sc_hd__(\w+) (\w+) \(([^;]+)\);", src):
        pins = dict(re.findall(r"\.(\w+)\(([^)]+)\)", body))
        out = next(p for p in ("Q", "X", "Y") if p in pins)
        driver[pins[out]] = name
        gates[name] = kind, pins, out
    deps = {n: sorted({driver[v] for k, v in pins.items() if k != op and v in driver})
            for n, (_, pins, op) in gates.items()}
    age = {}
    cells = []
    for name in TopologicalSorter(deps).static_order():
        kind, pins, op = gates[name]
        age[name] = max((age[p] for p in deps[name]), default=0) + (op == "Q")
        if op == "Q" and age[name] == 3:
            cells.append(dict(name="l0_" + name, type=build.mapper.RELAY, stage=0,
                              pins=dict(D=pins["D"], X=pins["Q"])))
        else:
            cells.append(dict(name=name, type=kind, pins=pins))
    outputs = []
    for b, net in re.findall(r"assign dot\[(\d+)\] = (\w+);", src):
        outputs.append("dot" + b)
        cells.append(dict(name="l1_" + b, type=build.mapper.RELAY, stage=1,
                          pins=dict(D=net, X=outputs[-1])))
    # Delay the short bypasses where a sum bit finishes before the carry
    # chain. For gates with a late input, delay only the earlier branch.
    pad = {72: 2, 74: 2, 75: 2, 83: 2, 70: 1, 73: 1, 78: 1, 82: 1}
    for c in list(cells):
        name = c["name"]
        if name.startswith("l0_mid_"):
            count = pad.get(int(name.split("_")[-1]), 0)
        elif name.startswith("l1_"):
            count = [3, 3, 3, 3, 3, 2, 1, 1, 0, 0][int(name[3:])]
        else:
            continue
        for i in range(count):
            net = f"pad_{name}_{i}"
            cells.append(dict(name=net, type="clkdlybuf4s25_1", pins={"A": c["pins"]["D"], "X": net + "_x"}))
            c["pins"]["D"] = net + "_x"
    for c in cells:
        if c["name"] in {"g_97", "g_98"}:
            for pin, old in c["pins"].items():
                if old in ("n373", "n377"):
                    c["pins"][pin] = old + "_delayed"
    for old in ("n373", "n377"):
        cells.append(dict(name="carry_pad_" + old, type="clkdlybuf4s25_1",
                          pins={"A": old, "X": old + "_delayed"}))
    branches = {"g_79": ["A1"], "g_236": ["A1"], "g_93": ["A1", "A2"]}
    for c in list(cells):
        for pin in branches.get(c["name"], []):
            net = "branch_" + c["name"] + pin
            cells.append(dict(name=net, type="clkdlybuf4s25_1",
                              pins={"A": c["pins"][pin], "X": net + "_x"}))
            c["pins"][pin] = net + "_x"
    return dict(cells=cells, outputs=outputs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--cluster", action="store_true", help="Also route the four-dot ngspice fixture")
    args = parser.parse_args()
    root = args.out.resolve()
    lib = Path(os.environ["SKY130HD"]) / LIB
    design = compressor()
    root.mkdir(parents=True)
    (root / "fast.json").write_text(json.dumps(dict(front_cycles=2, tag_depth=5, macs_per_cycle=16)) + "\n")
    s0 = build.DEFAULT_S0[:7] + ("nand2_1",)
    s1 = build.DEFAULT_S1[:9] + ("nand2_1",) * 3
    build.build_gen(root / "gen", lib, s0, s1, pointer=("inv_2", "inv_2"), fast=True)
    build.build_dot(root / "dot", lib, design=design)
    build_array.build_array(root / "array4", root / "gen", root / "dot", 4, 1.25, fast=True)
    if args.cluster:
        build.build_cluster(root / "cluster4", root / "gen", root / "dot", lib)


if __name__ == "__main__":
    main()
