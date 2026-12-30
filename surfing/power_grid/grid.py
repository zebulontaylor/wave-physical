"""DC screening of the compact layout's met1 rails and met4/met5 mesh."""

from collections import defaultdict
import json
import re

from surfing.assembly.geometry import cut_array, masters, nm, sections


def technology(folder):
    """Ohms per square or per cut, mA/µm or mA per cut."""
    routing = (folder / "sky130hd.tlef").read_text()
    nominal = (folder / "sky130_fd_sc_hd__nom.tlef").read_text()

    def read(text):
        if "RESISTANCE OHMS 1 ;" not in text or "DATABASE MICRONS 1000 ;" not in text:
            raise ValueError("unexpected units")
        r, limit = {}, {}
        for name, body in re.findall(r"^LAYER (met[145]|via[234]?)\n(.*?)^END \1$", text, re.M | re.S):
            value = re.search(r"RESISTANCE (RPERSQ )?([\d.]+) ;", body)
            if value:
                if bool(value[1]) != name.startswith("met"):
                    raise ValueError(f"unexpected resistance units for {name}")
                r[name] = float(value[2])
            limit[name] = float(re.search(r"DCCURRENTDENSITY AVERAGE ([\d.]+) ;", body)[1])
        return r, limit

    r, limit = read(nominal)
    wire, dc = read(routing)
    if (limit != dc or len(limit) != 7 or set(limit) != set(r)
            or any(r[k] != v for k, v in wire.items()) or len(wire) < 3):
        raise ValueError("different TLEF resistance or current tables")
    return r, limit


def mesh(body, arrays):
    """Keep each strap's centerline and prove the full Cartesian via pattern."""
    lines = defaultdict(dict)
    vias = defaultdict(dict)
    for row in re.split(r"\s+(?:\+ ROUTED|NEW) ", body)[1:]:
        m = re.fullmatch(r"(met\d) (\d+) \+ SHAPE (\w+) \( (\d+) (\d+) \) (.+)", row.strip())
        if not m:
            raise ValueError(f"unexpected supply segment {row}")
        layer, width, kind, x, y, end = m.groups()
        width, x, y = int(width), int(x), int(y)
        if not width:
            lo, hi, via, cuts = arrays[end]
            if (lo != layer or hi != f"met{int(layer[-1])+1}" or (x, y) in vias[via]
                    or via != ("via" if lo == "met1" else "via"+lo[-1])):
                raise ValueError(f"bad via placement {row}")
            vias[via][x, y] = cuts
            continue
        u, v = map(int, end.strip("( )").split())
        if kind == "DRCFILL" and layer in ("met2", "met3"):
            continue
        if layer == "met4":
            x, y, u, v = y, x, v, u
        if layer not in ("met1", "met4", "met5") or y != v or x >= u or y in lines[layer]:
            raise ValueError(f"bad strap {row}")
        lines[layer][y] = (x, u, width)
    for via, layer in (("via", "met1"), ("via2", "met1"), ("via3", "met1"), ("via4", "met5")):
        expected = {(x, y) for x in lines["met4"] for y in lines[layer]}
        if not expected or set(vias[via]) != expected:
            raise ValueError(f"missing or displaced {via} in grid")
        for x, y in expected:
            l, r, _ = lines[layer][y]
            b, t, _ = lines["met4"][x]
            if not (l <= x <= r and b <= y <= t):
                raise ValueError("via outside rail")
    return lines, vias


def pin_names(lef, sizes):
    """Verify that each supply's first met1 rectangle spans the row boundary."""
    pins = {}
    for name, body in re.findall(r"^MACRO (\w+)\n(.*?)^END \1$", lef, re.M | re.S):
        width, height = sizes[name]
        pins[name] = {}
        for pin, section in re.findall(r"^\s*PIN (vdd|vss|VPWR|VGND)\s+(.*?)^\s*END \1$",
                                       body, re.M | re.S):
            m = re.search(r"LAYER met1 ;\s+RECT ([^;]+);", section)
            if not m:
                raise ValueError(f"missing met1 pin {name}.{pin}")
            x, y, u, v = map(nm, m[1].split())
            power = pin in ("vdd", "VPWR")
            if (x, u, y+v) != (0, width, 2*height if power else 0) or y >= v:
                raise ValueError(f"unexpected supply pin {name}.{pin}")
            pins[name]["VDD" if power else "VSS"] = pin
    return pins


def read_grid(folder, filename="routed.def"):
    text = (folder / filename).read_text()
    if "UNITS DISTANCE MICRONS 1000 ;" not in text:
        raise ValueError("need 1 nm DEF units")
    die = tuple(map(int, re.search(r"DIEAREA \( 0 0 \) \( (\d+) (\d+) \)", text).groups()))
    arrays = {}
    for name, body in sections(text, "VIAS"):
        boxes = cut_array(body)
        arrays[name] = boxes[0][0], boxes[1][0], boxes[2][0], len(boxes)-2
    special = dict(sections(text, "SPECIALNETS"))
    if set(special) != {"VDD", "VSS"}:
        raise ValueError("expected VDD and VSS")
    grids = {net: mesh(body, arrays) for net, body in special.items()}
    for layer in ("met1", "met4", "met5"):
        stripes = sorted((offset, width) for lines, _ in grids.values()
                         for offset, (_, _, width) in lines[layer].items())
        if any(2*(b-a) <= wa+wb for (a, wa), (b, wb) in zip(stripes, stripes[1:])):
            raise ValueError(f"touching supply stripes on {layer}")
    lef = (folder / "cells.lef").read_text()
    sizes, _ = masters(lef)
    pins = pin_names(lef, sizes)
    cells = {}
    placed = {}
    for name, body in sections(text, "COMPONENTS"):
        m = re.fullmatch(r"(\S+) \+ (?:PLACED|FIXED) \( (\d+) (\d+) \) (N|FS|S|FN)", body.strip())
        if not m or name in placed:
            raise ValueError(f"bad placement {name}")
        master, x, y, orient = m.groups()
        placed[name] = master
        w, h = sizes[master]
        x, y = int(x), int(y)
        vdd, vss = (y+h, y) if orient in ("N", "FN") else (y, y+h)
        for net, center in [("VDD", vdd), ("VSS", vss)]:
            rails = grids[net][0]["met1"]
            if f"( * {pins[master][net]} )" not in special[net] or center not in rails:
                raise ValueError(f"unconnected {name} on {net}")
            left, right, _ = rails[center]
            if not left <= x < x+w <= right:
                raise ValueError(f"{name} supply pin outside {net} rail")
        if not master.startswith("pad"):
            cells[name] = (x+w//2, vdd, vss, w*h)
    graph = json.loads((folder/"graph.json").read_text())
    if placed != graph["physical_kinds"]:
        raise ValueError("graph and DEF disagree on placed masters")
    assists = {}
    for pin, (wire, sink) in graph["branches"].items():
        if sink.endswith((":fast", ":launch")):
            pins_on_net = graph["nets"][wire]
            driver, = [p for p, role in pins_on_net.items() if role == "output"]
            if pins_on_net[sink] != "input":
                raise ValueError(f"bad signal direction {sink}")
            assists[pin] = (driver.split(":")[0], sink.split(":")[0])
    return grids, cells, die, assists


def circuit(grid, cells, net, die, tech, extend=False, widen=()):
    """Optionally extend to the die and estimate new cut counts for 3.2 µm straps."""
    lines, vias = grid
    r, limit = tech
    edges = []
    ends = defaultdict(list)
    x4 = sorted(lines["met4"])
    loads = {n: ("met1", c[0], c[1 if net == "VDD" else 2]) for n, c in cells.items()}
    taps = defaultdict(set)
    for _, x, y in loads.values():
        taps[y].add(x)
    for layer, stripes in lines.items():
        for offset, (lo, hi, width) in stripes.items():
            if layer in widen:
                if width != 1600:
                    raise ValueError("only project from 1.6 µm straps")
                width *= 2
            if layer == "met4":
                coords = {*lines["met1"], *lines["met5"]}
            else:
                coords = set(x4)
                if layer == "met1":
                    coords.update(taps[offset])
            if extend and layer != "met1":
                lo, hi = 0, die[1 if layer == "met4" else 0]
            coords.update([lo, hi])
            points = [(layer, offset, k) if layer == "met4" else (layer, k, offset)
                      for k in sorted(coords)]
            if layer != "met1":
                ends[layer] += [points[0], points[-1]]
            for a, b in zip(points, points[1:]):
                length = abs(a[1]-b[1])+abs(a[2]-b[2])
                edges.append((a, b, layer, r[layer]*length/width, limit[layer]*width/1000))
    for via, spots in vias.items():
        level = 1 if via == "via" else int(via[-1])
        for (x, y), count in spots.items():
            # For this grid 3.2 µm fits twice the original columns. Widening
            # met5 also permits a second row of met4-to-met5 cuts.
            n = count * (2 if "met4" in widen else 1)
            if level == 4 and "met5" in widen:
                n *= 2
            edges.append(((f"met{level}", x, y), (f"met{level+1}", x, y), via, r[via]/n, limit[via]*n))
    return edges, ends, loads


def solve(edges, feeds, loads, draws, *, signed=False):
    """Sink currents in mA produce a positive voltage loss in mV on either supply."""
    import numpy as np
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.sparse.linalg import spsolve

    if draws.keys() != loads.keys() or (not signed and min(draws.values()) < 0):
        raise ValueError("bad current allocation")
    nodes = {k: i for i, k in enumerate(sorted({p for e in edges for p in e[:2]}))}
    ia, ib = [np.array([nodes[e[j]] for e in edges]) for j in (0, 1)]
    g = np.array([1/e[3] for e in edges])
    A = coo_matrix((np.r_[g, g, -g, -g], (np.r_[ia, ib, ia, ib], np.r_[ia, ib, ib, ia])),
                   shape=(len(nodes), len(nodes))).tocsr()
    if not feeds or connected_components(A, directed=False, return_labels=False) != 1:
        raise ValueError("unpowered or disconnected grid")
    i = np.zeros(len(nodes))
    for name, node in loads.items():
        i[nodes[node]] += draws[name]
    mask = np.ones(len(nodes), dtype=bool)
    mask[[nodes[k] for k in feeds]] = False
    v = np.zeros(len(nodes))
    v[mask] = spsolve(A[mask][:, mask], i[mask])
    branch = (v[ia]-v[ib])*g
    residual = i.copy()
    np.subtract.at(residual, ia, branch)
    np.add.at(residual, ib, branch)
    if (not np.all(np.isfinite(v)) or (not signed and min(v) < -1e-9)
            or np.max(abs(residual[mask])) > 1e-8
            or abs(sum(residual[~mask])-sum(draws.values())) > 1e-8
            or abs(np.dot(i, v)-np.dot(branch, branch/g)) > 1e-7):
        raise ValueError("DC conservation check failed")
    return {name: float(v[nodes[p]]) for name, p in loads.items()}, abs(branch).tolist()
