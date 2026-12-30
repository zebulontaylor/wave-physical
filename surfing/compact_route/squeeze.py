"""Minimize the long rail spans of an already placed tile."""

from collections import defaultdict
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.grouping.group import hpwl
from surfing.grouping.place import Rows, clear_gaps
from surfing.wires.report import distribution, group
from surfing.compact_route.route import HERE, DATA


def squeeze(layout, folder, seed=37, passes=140, tx=65, logic=52, leaf=.08, fill=.70):
    if passes < 2:
        raise ValueError("need at least two sweeps")
    executable = folder / "squeeze"
    subprocess.run(["g++", "-O3", "-std=c++17", str(HERE/"squeeze.cpp"), "-o", str(executable)],
                   check=True)
    rows = Rows(layout)
    x0, y0, orient, count, _ = layout.rows[0]
    if orient != "N" or not all(y == int(y0)+i*5440 for i, y in enumerate(rows.row)):
        raise ValueError("expected an unflipped bottom row")
    names = list(layout.instances)
    ids = {n: i for i, n in enumerate(names)}
    cells, nets = [], []
    logic_kinds = layout.graph.get("logic_kinds", DATA)
    for name in names:
        x, y, o = layout.instances[name]
        kind = layout.kind(name)
        movable = (kind in logic_kinds or kind in ("surf_rx", "surf_tx4", "surf_tx2")
                   or name.startswith("xp") and "_l" in name)
        cells.append([rows.width[name]//460, (x-int(x0))//460, (y-int(y0))//5440, int(o in ("FN", "S")),
                      int(movable and name not in layout.fixed)])
    for net, pins in layout.graph["nets"].items():
        if len(pins) < 2 or group(net) not in ("data", "leaf"):
            continue
        role = (2 if group(net) == "leaf" else
                int(any(k.startswith("xtx") and d == "output" for k, d in pins.items())))
        row = [role, len(pins)]
        for pin in pins:
            inst, port = pin.split(":")
            row.extend([ids[inst], *layout.lef[layout.kind(inst)][2][port]])
        nets.append(row)
    header = [len(layout.rows), count, len(cells), len(nets), seed, passes, tx, logic, leaf, fill]
    text = "".join(" ".join(map(str, row))+"\n" for row in [header, *cells, *nets])
    out = subprocess.run([str(executable)], input=text, capture_output=True, text=True, check=True)
    for name, line in zip(names, out.stdout.splitlines(), strict=True):
        x, y, mirror = map(int, line.split())
        layout.instances[name] = (int(x0)+x*460, int(y0)+y*5440, ("N", "FN", "FS", "S")[2*(y%2)+mirror])
    clear_gaps(layout)
    Rows(layout)


def stats(layout):
    classes = defaultdict(list)
    for n, pins in layout.graph["nets"].items():
        if len(pins) < 2 or group(n) not in ("leaf", "data"):
            continue
        label = "tx" if any(p.startswith("xtx") for p in pins) and n.startswith(("n", "t")) else group(n)
        classes[label].append(hpwl([layout.pin(p) for p in pins])/1000)
    return {k: distribution(v) for k, v in classes.items()}
