"""Check mixed row supplies, routing, source identity and interface loads."""

from collections import Counter
import json
import re
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_route.audit import rail_loads
from surfing.compact_route.ports import pins
from surfing.wires import report


def _landings(text):
    """Return the actual met1 footprint of each DEF via array in nanometres."""
    arrays = {}
    for name, rule in re.findall(r"^\s*- (\w+) \+ VIARULE M1M2_PR ([^;]+);", text, re.M):
        def pair(field):
            match = re.search(rf"{field} (\d+) (\d+)", rule)
            if not match:
                raise ValueError(f"{name} lacks {field}")
            return tuple(map(int, match.groups()))
        w, h = pair("CUTSIZE")
        sx, sy = pair("CUTSPACING")
        ex, ey = pair("ENCLOSURE")
        rows, cols = pair("ROWCOL")
        arrays[name] = (w*cols + sx*(cols-1) + 2*ex, h*rows + sy*(rows-1) + 2*ey)
    return arrays


def _footprint(power, body, expected, chains, arrays, die):
    """PDNGEN extends a followpin to include its complete met1 via landing."""
    if not die or not arrays:
        raise ValueError("missing die bounds or met1 via definitions")
    width, height = map(int, die.groups())
    stripes = {(int(x), int(w), int(y0), int(y1)) for w, x, y0, x1, y1 in re.findall(
        r"met4 (\d+) \+ SHAPE STRIPE \( (\d+) (\d+) \) \( (\d+) (\d+) \)", body) if x == x1}
    contacts = {(int(x), int(y)):name for x, y, name in re.findall(
        r"met1 0 \+ SHAPE STRIPE \( (\d+) (\d+) \) (\w+)", body)}
    if set(contacts) != chains or {y for _, y in contacts} != {y for _, _, y in expected}:
        raise ValueError(f"disconnected {power} stack or missing followpin contact")
    if {(x,y) for _, _, y in expected for x, _, low, high in stripes if low <= y <= high} != chains:
        raise ValueError(f"missing {power} contact at a met4 stripe crossing")
    result, extensions = set(), []
    for left, right, y in sorted(expected):
        low, high = left, right
        for (x, row), via in contacts.items():
            if y != row:
                continue
            w, h = arrays.get(via, (0, 0))
            if (not left <= x <= right or h != 480 or w <= 0 or w % 2 or
                    not any(x == cx and w == sw and bottom <= y <= top
                            for cx, sw, bottom, top in stripes)):
                raise ValueError(f"{power} array at {x},{y} does not match its met4 stripe")
            low, high = min(low, x-w//2), max(high, x+w//2)
        # Keep the full 480 nm rail and one met1 spacing inside the die.
        if min(low, width-high, y-240, height-y-240) < 140:
            raise ValueError(f"{power} rail at {y} violates die clearance")
        if low != left or high != right:
            extensions.append(dict(y_nm=y, left_nm=left-low, right_nm=high-right))
        result.add((low, high, y))
    return result, extensions


def supplies(text):
    """Require a continuous, via-connected met1 rail along every row edge."""
    rows = re.findall(r"^ROW \S+ (unithd|unithddbl) (\d+) (\d+) (N|FS) DO (\d+) BY 1 STEP 460 0 ;$",
                      text, re.M)
    expected = {"VDD": set(), "VSS": set()}
    for site, left, y, orient, count in rows:
        left, y, count = map(int, (left, y, count))
        bottom, top = ("VSS", "VDD") if orient == "N" else ("VDD", "VSS")
        expected[bottom].add((left, left+460*count, y))
        expected[top].add((left, left+460*count, y+(2720 if site=="unithd" else 5440)))
    if (not rows or expected["VDD"] & expected["VSS"]
            or len(expected["VDD"] | expected["VSS"]) != len(rows)+1):
        raise ValueError("rows are missing, shifted, or discontinuous")
    special = text.split("SPECIALNETS ", 1)[1].split("END SPECIALNETS", 1)[0]
    arrays = _landings(text)
    die = re.search(r"DIEAREA \( 0 0 \) \( (\d+) (\d+) \)", text)
    intervals = sorted((int(x)-int(w)//2, int(x)+int(w)//2) for w, x in re.findall(
        r"met4 ([1-9]\d*) \+ SHAPE STRIPE \( (\d+) \d+ \) \( \d+ \d+ \)", special))
    if any(end >= start for (_, end), (start, _) in zip(intervals, intervals[1:])):
        raise ValueError("overlapping vertical supply stripes")
    counts = {}
    for power, custom, hd in [("VDD", "vdd", "VPWR"), ("VSS", "vss", "VGND")]:
        body = re.search(rf"^\s*- {power} (.*?);", special, re.M | re.S)[1]
        if any(f"( * {pin} )" not in body for pin in (custom, hd)):
            raise ValueError(f"missing {power} connection to custom or HD pins")
        rails = set()
        for x0, y0, x1, y1 in re.findall(
                r"met1 480 \+ SHAPE FOLLOWPIN \( (\d+) (\d+) \) \( (\d+) (\d+) \)", body):
            if y0 != y1:
                raise ValueError("unexpected vertical rail")
            rails.add(tuple(map(int, (x0, x1, y0))))
        # The PDN stacks a via at each level up to the vertical met4 stripes.
        chains = None
        for i in (1, 2, 3):
            sites = {(int(x), int(y)) for x, y in re.findall(
                rf"met{i} 0 \+ SHAPE STRIPE \( (\d+) (\d+) \) via", body)}
            if chains is not None and sites != chains:
                raise ValueError(f"disconnected via on {power} met{i}")
            chains = sites
        footprint, extensions = _footprint(power, body, expected[power], chains, arrays, die)
        if rails != footprint:
            raise ValueError(f"{power} rails do not follow all row edges and via landings")
        if not all(any(x0 <= x <= x1 and y0 == y for x, y in chains)
                   for x0, x1, y0 in rails):
            raise ValueError(f"missing met1 to met4 via stack on {power}")
        counts[power] = dict(rails=len(rails), stacks=len(chains))
        if extensions:
            counts[power]["extensions"] = extensions
    return counts


def edge_supplies(text):
    """Count opposite-edge contact pairs and verify the expanded cut arrays."""
    die = re.search(r"DIEAREA \( 0 0 \) \( (\d+) (\d+) \)", text)
    width, height = map(int, die.groups())
    spec = text.split("SPECIALNETS ", 1)[1].split("END SPECIALNETS", 1)[0]
    counts = {}
    for net in ("VDD", "VSS"):
        body = re.search(rf"^\s*- {net} (.*?);", spec, re.M | re.S)[1]
        strips = {"met4": set(), "met5": set()}
        for layer, x0, y0, x1, y1 in re.findall(
                r"(met[45]) 3200 \+ SHAPE STRIPE \( (\d+) (\d+) \) \( (\d+) (\d+) \)", body):
            x0, y0, x1, y1 = map(int, (x0, y0, x1, y1))
            if layer == "met4" and (x0, y0, y1) == (x1, 0, height):
                strips[layer].add(x0)
            elif layer == "met5" and (y0, x0, x1) == (y1, 0, width):
                strips[layer].add(y0)
            else:
                raise ValueError(f"unexpected end of {net} {layer} stripe")
        vias = {(int(x), int(y)) for x, y in re.findall(
            r"met4 0 \+ SHAPE STRIPE \( (\d+) (\d+) \) via5_6_3200_3200_2_2_", body)}
        if not vias or vias != {(x, y) for x in strips["met4"] for y in strips["met5"]}:
            raise ValueError(f"incomplete 2x2 via4 coverage on {net}")
        counts[net] = dict(met4_stripes=len(strips["met4"]), met5_stripes=len(strips["met5"]),
                           via4_cuts=4*len(vias))
    return counts


def placed_grid(path):
    """Check a placement-only grid without claiming a detailed route."""
    result = json.loads((path/"placement.json").read_text())
    if result["routed"] or not (path/"edge_grid").is_file():
        raise ValueError("expected an edge-grid placement")
    for name, digest in result["sha256"].items():
        if not name.startswith("sky130hd.") and report.digest(path/name) != digest:
            raise ValueError(f"changed {name}")
    text = (path/"placed.def").read_text()
    clear = json.loads((path/"clearance.json").read_text())
    if clear["violations_nm"] or clear["instances"] != len(json.loads((path/"graph.json").read_text())["cells"]):
        raise ValueError("incomplete metal clearance check")
    return dict(result, rails=supplies(text), edge_grid=edge_supplies(text), clearance=clear)


def summarize(source, path):
    from surfing.registered_route import place, run
    results = json.loads((path / "results.json").read_text())
    for f, digest in results["sha256"].items():
        if report.digest(path / f) != digest:
            raise ValueError(f"changed {f}")
    g = json.loads((path / "graph.json").read_text())
    graph, deck = run.graph_from(source, split=g.get("split", False), spares=g.get("spares", False))
    if deck != (path / "source.spice").read_text():
        raise ValueError("physical device list does not match the interface")
    for key in ("cells", "nets", "ports", "physical_kinds", "source_spef_sha256"):
        if g[key] != graph[key]:
            raise ValueError(f"changed {key}")
    rc, sinks = report.extract((path/"routed.spef").read_text(), graph["nets"])
    if (rc != json.loads((path/"rc.json").read_text()) or
            sinks != json.loads((path/"sink_r.json").read_text()) or
            report.branches(graph["branches"], rc, sinks) !=
            json.loads((path/"branches.json").read_text())):
        raise ValueError("reduced wire loads differ from the SPEF")
    rails = rail_loads(dict(graph, design=graph["design"].removesuffix("_reg")), rc)
    extra = {}
    if graph.get("source_stage") == "placement":
        if (g.get("source_manifest_sha256") != graph["source_manifest_sha256"]
                or g.get("source_stage") != "placement"):
            raise ValueError("unverified source placement")
        extra["placement_template"] = dict(manifest_sha256=g["source_manifest_sha256"],
                                           placed_def_sha256=graph["source_placement_sha256"])
    if (path / "guides.tcl").exists():
        from surfing.compact_repairs import guides
        info = guides.run(path, verify=True)
        files = ("guides.tcl", "guides.py", "capacity.tsv", "route.guide",
                 "imported.guide", "repairs.json", "repaired.guide")
        if (path / "leaf_guides").exists():
            files += ("leaf_guides",)
        extra.update(repaired_guides=info["changed"],
                     guide_sha256={f: report.digest(path / f) for f in files})
    edge = (path / "edge_grid").is_file()
    if (path / "route.tcl").read_text() != run.route_tcl(guides=bool(extra), edge_grid=edge):
        raise ValueError("routing template changed")
    clearance = json.loads((path / "clearance.json").read_text())
    if clearance["violations_nm"] or clearance["instances"] != len(g["cells"]):
        raise ValueError("unverified met2 clearance")
    if g["design"] == "tile_reg":
        from surfing.registered_route import tile
        layout = tile.check_layout(source, path)
    else:
        layout = place.check_layout(source, path)
    routed = (path / "routed.def").read_text()
    rail = supplies(routed)
    if edge:
        extra["edge_grid"] = edge_supplies(routed)
    if g.get("split"):
        extra["split"] = True
    if g.get("spares"):
        loads = run.capture_loads()
        for name, (_, nodes) in loads.items():
            if name+":A" not in sinks or nodes["Y"] in rc:
                raise ValueError(f"wrong extracted load or output for {name}")
        extra["capture_loads"] = dict(cells=len(loads), area_um2=round(
            len(loads)*g["widths"][run.HD+"clkinv_2"]*.46*2.72, 4))
    masters = Counter(re.findall(r"^\s*- \w+ (\w+) \+ (?:PLACED|FIXED) \(", routed, re.M))
    if masters != g["counts"]:
        raise ValueError("router changed cell types")
    area = sum(count*g["widths"][kind]*.46*(2.72 if kind.startswith(run.HD) else 5.44)
               for kind, count in masters.items())
    if (round(area, 4) != results["cell_area_um2"] or
            layout["placed_core_area_um2"] != results["placed_core_area_um2"]):
        raise ValueError("area mismatch")
    return dict(layout=layout, rail_loads=rails, hd_rows=g["hd_rows"], rails=rail, hd_lef_sha256=g["hd_lef_sha256"],
                boundary_area_um2=g["boundary_area_um2"], interface=pins(path),
                core_cell_area_um2=g["core_cell_area_um2"], route=results, **extra)
