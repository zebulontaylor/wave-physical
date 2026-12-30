"""Rebalance the passing dot placement without changing timing assignments."""

import json
import subprocess
from tempfile import TemporaryDirectory

from surfing.compact_route.refine import output_risks
from surfing.grouping.group import Placement
from surfing.grouping.place import Rows, clear_gaps
from surfing.pre_rc.estimate import DEFAULT
from surfing.wires.report import digest
from .profile import BASE, BUILD, HERE


def objectives(graph, ref):
    """Use calibrated wire C in fF and stage-relative arrival in ps."""
    for name, pins in graph["nets"].items():
        if name.startswith("p0_"):
            weak = max(0., 1.72 - ref["min_leaf_v"].get(name, 1.8))
            if "_l" in name:
                yield 1, 1 + 36*weak, 25, [name]
            else:
                yield 2, 1, 17, [name]
        if not name.startswith("t"):
            continue
        pair = [name, "n"+name[1:]]
        driver, = (key.split(":")[0] for key, role in pins.items() if role == "output")
        ports = graph["cells"][driver][1]
        src = ports.get("fast", ports.get("launch"))
        # The largest valley in the reference burst occurs on pair 187.
        # Pair 140 also limits recovery in the four-dot control.
        weight = {187: 5., 140: 2.5}.get(int(name[1:]), 1.)
        yield 0, weight, 9 if driver.startswith("xtx") else 8.5, pair
        for key, role in pins.items():
            if role == "input" and key.startswith("xg"):
                dst = graph["cells"][key.split(":")[0]][1]["fast"]
                yield 3, 1, ref["residual_ps"][key], [*pair, src, dst]


def _search(layout, executable, seed, passes, phase, balance, leaf, fill):
    ref = json.loads((HERE/"reference.json").read_text())
    if (digest(BASE/"placed.def") != ref["placed_sha256"]
            or digest(BASE/"graph.json") != ref["graph_sha256"]
            or Placement(BASE).instances != layout.instances
            or json.loads((BASE/"graph.json").read_text()) != layout.graph):
        raise ValueError("expected dot4_tight reference placement and graph")
    fit = json.loads(DEFAULT.read_text())
    rows = Rows(layout)
    left, bottom, _, count, _ = layout.rows[0]
    x0, y0 = int(left), int(bottom)
    names = list(layout.instances)
    ids = {n: i for i, n in enumerate(names)}
    cells, wires, terms = [], [], []
    frozen = set()
    for name in names:
        x, y, o = layout.instances[name]
        mobile = (name not in layout.fixed and
                  (name.startswith("xg") or name.startswith("xp") and "_l" in name))
        if not mobile:
            frozen.add(name)
        cells.append([rows.width[name]//460, (x-x0)//460, (y-y0)//5440, int(o in ("FN", "S")),
                      int(mobile)])
    nets = {}
    for role, weight, target, keys in objectives(layout.graph, ref):
        for net in keys:
            if net in nets:
                continue
            nets[net] = len(wires)
            pins = layout.graph["nets"][net]
            row = [len(pins), *fit["tree_cap_ff" if len(pins) > 3 else "cap_ff"]]
            for pin in sorted(pins, key=lambda k: pins[k] != "output"):
                inst, port = pin.split(":")
                row.extend([ids[inst], *layout.lef[layout.kind(inst)][2][port]])
            wires.append(row)
        terms.append([role, weight, target, *(nets[k] for k in keys)])
    header = [len(layout.rows), count, len(cells), len(terms), len(wires),
              seed, passes, phase, balance, leaf, fill]
    text = "".join(" ".join(map(str, row))+"\n" for row in [header, *cells, *wires, *terms])
    out = subprocess.run([str(executable)], input=text, capture_output=True, text=True, check=True)
    fixed = layout.fixed
    original = layout.instances.copy()
    try:
        layout.fixed = frozen
        for name, line in zip(names, out.stdout.splitlines(), strict=True):
            x, y, mirror = map(int, line.split())
            orientation = ("N", "FN", "FS", "S")[2*(y%2)+mirror]
            layout.instances[name] = (x0+x*460, y0+y*5440, orientation)
        clear_gaps(layout)
        if any(original[k] != layout.instances[k] for k in frozen):
            raise ValueError("moved a frozen cell")
        if output_risks(layout, (BASE/"placed.def").read_text()):
            raise ValueError("parity pin too close to met3 power landing")
        Rows(layout)
    except Exception:
        layout.instances = original
        raise
    finally:
        layout.fixed = fixed


def optimize(layout, *, seed=10, passes=40, phase=1.2, balance=8., leaf=1.4, fill=.85):
    """Modify dot4_tight coordinates in place. Keep horizontal mirroring fixed."""
    if passes < 2:
        raise ValueError("expected at least two sweeps")
    work = BUILD/"matched_place"
    work.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=work) as scratch:
        exe = scratch+"/search"
        subprocess.run(["g++", "-O3", "-std=c++17", str(HERE/"search.cpp"), "-o", exe],
                       check=True)
        _search(layout, exe, seed, passes, phase, balance, leaf, fill)
