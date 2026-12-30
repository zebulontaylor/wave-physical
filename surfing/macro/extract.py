"""Validate a flattened Magic extraction against the two-bit adder schematic."""

from collections import Counter, defaultdict
from decimal import Decimal
from hashlib import sha256
import subprocess
import xml.etree.ElementTree as ET

from surfing.macro.route import HEIGHT
from cells import checks
from surfing.layout import build, compare, deck


def recolor(devices, prior, classes):
    """Classify wires by their attached terminals, distinguishing gate and bulk."""
    neighbors = defaultdict(list)
    for m, length, width, pins in devices:
        d, g, s, b = (prior.get(name, 0) for name in pins)
        device = (m, length, width, min(d, s), g, max(d, s), b)
        for role, wire in zip("dgdb", pins, strict=True):
            neighbors[wire].append((role, device))
    colors = {}
    for wire, nodes in neighbors.items():
        signature = (prior.get(wire, 0), tuple(sorted(nodes)))
        colors[wire] = classes.setdefault(signature, 1+len(classes))
    return colors


def match(reference, actual, signals):
    """Resolve internal wire names and verify the complete four-terminal graph."""
    ref, dut = map(compare.combine_parallel, (reference, actual))
    a = {name: i+1 for i, name in enumerate(sorted(signals))}
    b = a.copy()
    a["0"] = a.pop("vss")
    while True:
        classes = {}
        old = len(set(a.values()))
        a = recolor(ref, a, classes)
        b = recolor(dut, b, classes)
        if Counter(a.values()) != Counter(b.values()):
            raise ValueError("Extracted MOS graph differs from schematic")
        inverse = {label: name for name, label in a.items()}
        if len(inverse) == len(a):
            break
        if len(inverse) <= old:
            raise ValueError("Indistinguishable internal nodes")
    names = {name: inverse[label] for name, label in b.items()}
    if any(names.get(k) != ("0" if k == "vss" else k) for k in signals):
        raise ValueError("Missing or incorrect signal label")
    translated = [(m, l, w, tuple(names[n] for n in pins)) for m, l, w, pins in actual]
    if Counter(ref) != Counter(compare.combine_parallel(translated)):
        raise ValueError("Device type, geometry or connections differ")
    return names


def ff(token):
    if token in ("0", "-0"):
        return Decimal(0)
    if token.endswith(("f", "p")):
        value = Decimal(token[:-1]) * (1000 if token.endswith("p") else 1)
        if value > 0:
            return value
    raise ValueError(f"Unexpected capacitor {token}")


def root(wire):
    """Magic gives subnodes .t or .n suffixes and drops the trailing #."""
    base = wire.partition(".")[0]
    return base.rstrip("#")+"#" if base.startswith("a_") else base


def components(edges):
    """Check one connected resistor network per original node, including power."""
    seen = set()
    nets = {}
    for start in edges:
        if start in seen:
            continue
        key = root(start)
        if key in nets:
            raise ValueError(f"Disconnected resistor network {key}")
        stack = [start]
        count = 0
        while stack:
            node = stack.pop()
            if node not in seen:
                if root(node) != key:
                    raise ValueError(f"Short between {start} and {node}")
                seen.add(node)
                count += 1
                stack.extend(edges[node])
        nets[key] = count
    return nets


def matrix(caps):
    result = defaultdict(Decimal)
    for _, a, b, value in caps:
        key = tuple(sorted(root(k) if k != "0" else "vss" for k in (a, b)))
        if ff(value):
            result[key] += ff(value)
    return result


def netlist(macro, text, distributed):
    """Validate C and RC extractions independently before exporting BSIM devices."""
    schematic = [fet for _, _, group in macro.instances.values() for fet in group]
    elements = compare.read(text)[macro.name][2]
    mos = [(row, params) for row, params in elements if row[0].startswith("x")]
    devices = list(compare.flatten({macro.name: ([], {}, mos)}, macro.name))
    names = match(schematic, devices, macro.labels)
    flat_caps = [row for row, _ in elements if row[0].startswith("c")]
    flat = matrix(flat_caps)
    raw = distributed.replace("\n+", " ").splitlines()
    subckt, = [line for line in raw if line.startswith(".subckt")]
    if sorted(subckt.split()[2:]) != sorted(macro.labels):
        raise ValueError("Unexpected probe list")
    network = defaultdict(set)
    rc_caps, rc_mos, lines = [], [], []
    terminals = set()
    resistors = 0
    for line in raw:
        if not line or line.startswith(("*", ".")):
            continue
        tokens, params = compare.split(line)
        inst, *pins, kind = tokens
        if inst.startswith("x"):
            terminals.update(pins)
            rc_mos.append(([inst, *(root(n) for n in pins), kind], params))
            if set(params) != {"l", "w", "ad", "as", "pd", "ps"} or min(map(Decimal, params.values())) <= 0:
                raise ValueError(line)
        elif inst.startswith("r"):
            resistors += 1
            a, b = pins
            if not Decimal(kind).is_finite() or Decimal(kind) <= 0 or a == b:
                raise ValueError(line)
            network[a].add(b)
            network[b].add(a)
        elif inst.startswith("c"):
            if not ff(kind):
                continue
            rc_caps.append(tokens)
        else:
            raise ValueError(line)
        lines.append(line.replace(" vss ", " 0 "))
    if mos != rc_mos:
        raise ValueError("RC extraction changed a device or terminal")
    sizes = components(network)
    if set(sizes) != set(names) or not macro.labels.keys() <= network.keys():
        raise ValueError("Missing RC network or probe")
    if not terminals <= network.keys():
        raise ValueError("Disconnected MOS terminal")
    if not all(n in network for row in rc_caps for n in row[1:3] if n != "0"):
        raise ValueError("Floating capacitor terminal")
    rc = matrix(rc_caps)
    # Distributing the substrate capacitance changes its rounded value.
    if flat.keys() != rc.keys() or any(v != rc[k] for k, v in flat.items() if "vss" not in k):
        raise ValueError("Coupled nodal capacitances differ")
    incident = defaultdict(Decimal)
    for key, value in rc.items():
        for n in key:
            incident[n] += value
    coupling = sum(v for k, v in rc.items() if not {"vss", "vdd"}.intersection(k))
    summary = dict(fets=len(devices), schematic_fets=len(schematic), nodes=len(names),
                   rc_nodes=len(network), resistors=resistors,
                   capacitors=len(rc_caps), total_ff=float(sum(rc.values())),
                   coupling_ff=float(coupling), flat_total_ff=float(sum(flat.values())),
                   incident_ff={k: float(incident[k]) for k in sorted(macro.terminals)})
    return deck.shared("\n".join(lines)+"\n"), summary, names


def rc_script(macro):
    commands = ["scalegrid 1 2", "drc off", f"gds read ../{macro.name}.gds", f"load {macro.name}"]
    for _, x, y in macro.labels.values():
        commands.extend([f"box values {x}nm {y}nm {x}nm {y}nm", "port make"])
    commands.extend(["port renumber", "select top cell", "extresist threshold 0",
                     "extresist mindelay 0", "extresist minres 1000", "extract do resistance"])
    return "\n".join(commands)+"\n"+checks().replace("ext2spice cthresh 0",
        "ext2spice cthresh 0\next2spice rthresh 0\next2spice extresist on")


def layout(macro, folder):
    """Build the layout, check the GDS round trip, and run both DRC decks."""
    for directory in [folder, folder/"readback", folder/"rc"]:
        directory.mkdir(parents=True, exist_ok=True)
    original = build.invoke(macro.name, macro.script(), folder)
    flat = build.invoke(macro.name, f"scalegrid 1 2\ndrc off\ngds read ../{macro.name}.gds\nload {macro.name}\n"
                        + checks(), folder/"readback")
    if original != flat:
        raise ValueError("GDS round trip changed the extracted netlist")
    rc = build.invoke(macro.name, rc_script(macro), folder/"rc")
    report = folder/(macro.name+".lyrdb")
    report.unlink(missing_ok=True)
    with (folder/"klayout.log").open("w") as log:
        subprocess.run(["klayout", "-b", "-r", build.TECH.parent/"sky130.lydrc",
                        "-rd", f"input={macro.name}.gds", "-rd", "topcell="+macro.name,
                        "-rd", "output="+report.name], cwd=folder, stdout=log, stderr=log,
                       check=True)
    return flat, rc


def verify_drc(macro, folder):
    report = folder/(macro.name+".lyrdb")
    root = ET.parse(report)
    if (root.find("items") is None or root.findall("items/item")
            or not root.findall("categories/category")):
        raise ValueError(f"Check DRC at {report}")
    for subdir in [folder, folder/"readback", folder/"rc"]:
        text = (subdir/(macro.name+".log")).read_text()
        if 'DRC style is now "drc(full)"' not in text or "Total DRC errors found: 0" not in text:
            raise ValueError(f"Missing Magic DRC in {subdir}")


def geometry(macro, folder, reuse=False):
    if reuse:
        def verify(subdir, script):
            if (subdir/(macro.name+".tcl")).read_text() != script:
                raise ValueError(f"Stale script in {subdir}")
            return (subdir/(macro.name+".spice")).read_text()
        flat = verify(folder, macro.script())
        rc = verify(folder/"rc", rc_script(macro))
        if flat != (folder/"readback"/(macro.name+".spice")).read_text():
            raise ValueError("GDS round trip changed the extracted netlist")
    else:
        flat, rc = layout(macro, folder)
    verify_drc(macro, folder)
    text, report, names = netlist(macro, flat, rc)
    log = (folder/"rc"/(macro.name+".log")).read_text()
    for tag in ("Total Nets", "Nets extracted", "Nets output"):
        if f"{tag}: {report['nodes']}" not in log.splitlines() and not any(
                row.startswith(f"{tag}: {report['nodes']} (1.") for row in log.splitlines()):
            raise ValueError(f"Check RC coverage for {tag}")
    width = macro.width/1000
    height = (len(macro.rows)*HEIGHT+340)/1000
    report.update(magic_drc_errors=0, klayout_drc_items=0, gds_roundtrip=True,
                  mos_graph_match=True, rc_graph_match=True, cells=len(macro.instances), width_um=width, height_um=height,
                  footprint_um2=round(width*height, 4),
                  cell_area_um2=sum(c.width*HEIGHT for c, *_ in macro.instances.values())/1e6,
                  routed_nets=len(macro.routes), signal_probes=len(macro.terminals),
                  drawing_sha256=sha256(macro.script().encode()).hexdigest(),
                  flat_sha256=sha256(flat.encode()).hexdigest(), rc_sha256=sha256(rc.encode()).hexdigest(),
                  body_sha256=sha256(text.encode()).hexdigest())
    output = folder/"body.spice"
    if not reuse:
        output.write_text(text)
    if output.read_text() != text:
        raise ValueError("Stale simulation library")
    return text, report, names
