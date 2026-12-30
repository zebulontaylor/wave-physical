"""Measure the timing network and static-D capture clocks on the dot4_reg interconnect."""

import json
from argparse import ArgumentParser
from pathlib import Path

from surfing.burst_clock import bench
from surfing.burst_energy.adapter import Gate, patch
from surfing.readout import registered as reg
from surfing.root_drive import drive
from surfing.tree.tree import PAD_FF

TRIAL = bench.Trial("AI", step=5)
STOP = 7800


def pin_caps(files):
    """Ground metal coupling at removed cells, as in the tree timing fixtures."""
    result = {}
    for body in files.values():
        for chunk in body.split(".subckt ")[1:]:
            header, *lines = chunk.splitlines()
            name, *pins = header.split()
            for pin in ("fast", "launch"):
                if pin not in pins:
                    continue
                incident = [
                    line.split()[-1]
                    for line in lines
                    if line.startswith("C") and pin in line.split()[1:3]
                ]
                if not incident or not all(s.endswith("f") for s in incident):
                    raise ValueError(f"missing metal capacitance on {name}:{pin}")
                metal = sum(float(s[:-1]) for s in incident)
                result[name] = round(metal + (2 if pin == "launch" else 1) * PAD_FF, 6)
    return result


def circuit(gated):
    g, d, devices = reg.source(bench.ROOT)
    names, models = reg.terminals(g, devices)
    wires, stats = reg.extracted(bench.ROOT, g, names)
    keep = {
        name: line
        for name, line in zip(devices, models, strict=True)
        if name.startswith(("xsp", "xb0_", "xp0_", "cpadp0_", "xcap", "xout", "xlc"))
    }
    nets = {net for instance in keep for net in g["cells"][instance][1].values()}
    loads = []
    caps = pin_caps(d["cell_files"])
    timing = []
    for net in sorted(nets):
        for terminal, direction in g["nets"][net].items():
            owner, _, pin = terminal.partition(":")
            if owner in keep or owner in g["ports"]:
                continue
            if direction == "output":
                if not owner.startswith("xrx") or names[terminal] != net:
                    raise ValueError(f"unexpected cut source {terminal}")
                loads.append(f"V{net} {net} 0 0")
                continue
            if pin in ("fast", "launch"):
                cap = caps[g["physical_kinds"][owner]]
                timing.append(names[terminal])
            elif pin == "GATE_N":
                cap = drive.CAP["dlxtn_1"]
            else:
                raise ValueError(f"unexpected cut load {terminal}")
            loads.append(f"Ccut_{owner} {names[terminal]} 0 {cap}f")
    if sorted(timing) != sorted(p for bank in d["pins"]["leaves"] for p in bank):
        raise ValueError("timing loads differ from the dot graph")
    rc = list(drive.selected_wires(g, names, wires, nets))
    original = bench.deck(TRIAL)
    body = original.replace(".option scale=1u klu", ".option scale=1u sparse").splitlines()
    prefix = [line for line in d["deck"].splitlines() if line.startswith(".include ")]
    body[1:1] = [line for line in prefix if line not in body]
    start = body.index(bench.root_load()[0][0])
    load = "\n".join(
        [*keep.values(), *loads, *rc, *(f"Cout{i} out{i} 0 6f" for i in range(10)), ".control"]
    )
    driven = drive.attach(dict(d, deck=load), 1)["deck"].splitlines()
    body[start : body.index("Cselect select 0 2f")] = driven[:-1]
    saves = sorted({names[terminal] for net in nets for terminal in g["nets"][net]})
    idx = body.index(".control")
    body[idx:idx] = [
        ".save i(vdd)",
        *(".save " + " ".join(f"v({s})" for s in saves[i : i + 24]) for i in range(0, len(saves), 24)),
        ".nodeset v(burst_lq)=0 v(burst_lqn)=1.8 v(select)=0 v(clk)=0",
        *(f".nodeset v(xout{i}.a_891_413#)=0 v(xout{i}.a_1059_315#)=1.8" for i in range(10)),
    ]
    body[-2] = f".tran {TRIAL.step}p {STOP}p 0 {TRIAL.step}p"
    deck = "\n".join(body) + "\n"
    if gated:
        deck = patch(deck, Gate())
    info = {
        "spef_sha256": stats["spef_sha256"],
        "graph_sha256": stats["graph_sha256"],
        "inherited_cells": len(keep),
        "nets": len(nets),
        "omitted_load_ff": caps,
        "resistors": sum(r.startswith("R") for r in rc),
        "caps": len(rc) - sum(r.startswith("R") for r in rc),
        "cut_sources": sum(x.startswith("V") for x in loads),
        "cut_loads": sum(x.startswith("C") for x in loads),
    }
    return dict(d, deck=deck, fixture=info, source={"stop_ps": STOP})


if __name__ == "__main__":
    from surfing.burst_energy import timing

    p = ArgumentParser(description=__doc__)
    p.add_argument("dest", type=Path)
    p.add_argument("--simulate", action="store_true")
    p.add_argument("--output", type=Path)
    args = p.parse_args()
    output = args.output or args.dest
    cases = {}
    for branch in ("original", "gated"):
        design = circuit(branch == "gated")
        if args.simulate:
            reg.simulate(design, args.dest / branch)
        cases[branch] = timing.collect(design, args.dest / branch, output)
    result = timing.compare(output, cases, design["fixture"])
    (output / "results.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(result["saved_pj"], result["saved_percent"])
