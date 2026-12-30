"""Check port-labelled MOS graphs and export physical views of generated cells."""

from collections import defaultdict
from copy import deepcopy
from decimal import Decimal
import re

from draw import HEIGHT, SUPPLY
from abstract import collect, rect
from compare import combine_parallel, flatten, match, read

MODEL = {kind: f"sky130_fd_pr__{kind}fet_01v8" for kind in SUPPLY}


def directions(placement, outputs=None):
    """Infer CMOS outputs from diffusion connections unless explicitly given."""
    ports = set(placement.ports) - set(SUPPLY.values())
    driven = {n for dev in placement.devices for n in (dev.d, dev.s)}
    if outputs is None:
        outputs = ports & driven
    if not set(outputs) <= ports:
        raise ValueError("Unknown output or supply in output list")
    return {p: "OUTPUT" if p in outputs else "INPUT" for p in sorted(ports)}


def macro(cell, signals):
    """Expose connected pin metal and mark all other routing shapes as obstacles."""
    if cell.pins.keys() != signals.keys():
        raise ValueError(f"{cell.name} pins differ from the requested interface")
    lines = [f"MACRO {cell.name}", "  CLASS CORE ;", "  ORIGIN 0 0 ;",
             f"  SIZE {cell.width/1000:.3f} BY {HEIGHT/1000:.3f} ;",
             "  SYMMETRY X Y ;", "  SITE unithddbl ;"]
    metal = {layer: {tuple(b) for l, *b in cell.rects if l == layer}
             for layer in ("m1", "m2", "m3")}
    for name, (layer, x, y) in cell.labels.items():
        use = {"vss": "GROUND", "vdd": "POWER"}.get(name, "SIGNAL")
        direction = signals.get(name, "INOUT")
        if use == "SIGNAL":
            box = (x-140, y-190, x+140, y+190)
            if layer != "m2" or x % 460 != 230:
                raise ValueError(f"Pin {name} is off the met2 routing grid")
        else:
            box = (0, y-170, cell.width, y+170)
        if box not in metal[layer]:
            raise ValueError(f"Missing or shorted pin {cell.name}.{name}")
        shapes = collect(metal[layer], box)
        lines.extend([f"  PIN {name}", f"    DIRECTION {direction} ;",
                      f"    USE {use} ;", "    PORT", f"      LAYER met{layer[1]} ;",
                      *(rect(b) for b in shapes), "    END", f"  END {name}"])
    lines.extend(["  OBS", "    LAYER li1 ;", rect((0, 0, cell.width, HEIGHT))])
    for layer, boxes in metal.items():
        if boxes:
            lines.append(f"    LAYER met{layer[1]} ;")
            lines.extend(rect(box) for box in sorted(boxes))
    lines.extend(["  END", f"END {cell.name}", ""])
    return "\n".join(lines)


def access(cell):
    """Land every signal via and apply the row's supply clearances concurrently."""
    c = deepcopy(cell)
    for layer, x0, y0, x1, y1 in cell.rects:
        if not 0 <= x0 < x1 <= cell.width:
            raise ValueError(f"{layer} leaves the horizontal cell boundary")
        if layer in ("m2", "m3"):
            clearance = 325 if layer == "m2" else 465
            if min(y0, HEIGHT-y1) < clearance:
                raise ValueError(f"{layer} overlaps the reserved supply space")
    for y in (0, HEIGHT):
        c.rect("m1", 0, y-240, cell.width, y+240)
        c.rect("m2", 0, y-185, cell.width, y+185)
    for x, y in cell.pins.values():
        c.pad("v2", x, y, 140, 140)
        c.pad("m3", x, y, 370, 165)
    return c


def expected(placement):
    return [(MODEL[d.kind], Decimal("0.15"), Decimal(d.width)/1000,
             (d.d, d.g, d.s, d.b)) for d in placement.devices]


def checked_deck(placement, text, *, name=None):
    """Bind the extracted body and external pins, preserving every physical finger."""
    netlist = read(text)
    ports, _, body = netlist[placement.name]
    if ports:
        raise ValueError("Unexpected predeclared ports in Magic extraction")
    fets = [(tok, params) for tok, params in body if tok[0].startswith("x")]
    caps = [tok for tok, _ in body if tok[0].startswith("c")]
    netlist[placement.name] = [], {}, fets
    drawn = list(flatten(netlist, placement.name))
    if len(drawn) != sum(map(len, placement.rows.values())):
        raise ValueError("Extracted finger count differs from placement")
    fixed = {p:p for p in (*placement.ports, "vss", "vdd")}
    mapping = match(combine_parallel(expected(placement)), combine_parallel(drawn), fixed)
    if "vss" not in placement.ports:
        mapping["vss"] = "0"
    lines = [" ".join((".subckt", name or placement.name, *placement.ports))]
    for tokens, params in fets:
        instance, *nodes, model = tokens
        if set(params) != {"l", "w", "as", "ps", "ad", "pd"}:
            raise ValueError(f"Unexpected extraction geometry {tokens}")
        lines.append(" ".join([instance.upper(), *(mapping[k] for k in nodes), model,
                               *(f"{k}={v}" for k,v in params.items())]))
    total = defaultdict(Decimal)
    for inst, a, b, cap in caps:
        if cap == "0":
            continue
        if not re.fullmatch(r"[0-9.]+f", cap):
            raise ValueError(f"Expected capacitance in fF, got {cap}")
        a, b = mapping[a], mapping[b]
        lines.append(" ".join((inst.upper(), a, b, cap)))
        total[a] += Decimal(cap[:-1])
        total[b] += Decimal(cap[:-1])
    lines.append(".ends\n")
    return "\n".join(lines), {k: float(total[k]) for k in sorted(total)}
