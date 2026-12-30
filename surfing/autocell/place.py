"""Place SKY130 1.8 V MOS subcircuits on two rows. All dimensions are in nm."""

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal, DecimalException
from functools import lru_cache
from itertools import pairwise
from pathlib import Path
from random import Random
import re


@dataclass(frozen=True)
class Device:
    kind: str
    d: str
    g: str
    s: str
    b: str
    width: int


@dataclass(frozen=True)
class Placed:
    device: Device
    x: int
    left: str
    right: str
    share_left: bool


@dataclass
class Placement:
    name: str
    ports: tuple[str, ...]
    devices: tuple[Device, ...]  # Logical transistors, before folding.
    rows: dict[str, list[Placed]]


MAX_WIDTH = {"n": 1500, "p": 2000}
MAX_COMPLEMENTARY = 2400
MAX_SPAN = 29440
PITCHES = (480, 510, 690, 920)
BODY = {"n": "vss", "p": "vdd"}
MODELS = {f"sky130_fd_pr__{k}fet_01v8": k for k in BODY}


def _read(paths):
    """Read X-instance subcircuits with dimensions in micrometres (scale=1u)."""
    cells = {}
    for path in paths:
        name = None
        for line in re.sub(r"\n[ \t]*\+", " ", Path(path).read_text()).splitlines():
            line = line.strip().lower()
            if not line or line.startswith("*"):
                continue
            words, params = [], {}
            for part in line.split():
                key, sep, val = part.partition("=")
                if sep:
                    if not key or not val or key in params:
                        raise ValueError(f"Invalid parameter {part!r} in {line}")
                    params[key] = val
                elif params or not re.fullmatch(r"[a-z0-9_]+|\.subckt|\.ends", part):
                    raise ValueError(f"Unsupported SPICE syntax in {line}")
                else:
                    words.append(part)
            if not words:
                raise ValueError(f"Missing statement in {line}")
            op, *nodes = words
            if op == ".subckt" and nodes and name is None:
                name, *ports = nodes
                if name in cells or name in MODELS:
                    raise ValueError(f"Duplicate subcircuit {name}")
                if len(set(ports)) != len(ports) or "0" in ports:
                    raise ValueError(f"Invalid port list for {name}")
                body = {}
                cells[name] = tuple(ports), params, body
            elif op == ".ends" and name and nodes in ([], [name]) and not params:
                name = None
            elif name and op.startswith("x") and nodes:
                if op in body:
                    raise ValueError(f"Duplicate instance {op} in {name}")
                body[op] = nodes[:-1], nodes[-1], params
            else:
                raise ValueError(f"Unsupported SPICE statement in {path}: {line}")
        if name:
            raise ValueError(f"Missing .ends for {name}")
    return cells


def _value(expr, env):
    """Evaluate literal dimensions, parameter references and products such as {2*wn}."""
    expr = str(expr).lower()
    if expr.startswith("{") and expr.endswith("}"):
        expr = expr[1:-1]
    result = Decimal(1)
    for term in expr.split("*"):
        try:
            result *= env[term] if term in env else Decimal(term)
        except DecimalException as exc:
            raise ValueError(f"Unknown parameter or unsupported expression {expr!r}") from exc
    if not result.is_finite():
        raise ValueError(f"Invalid dimension {expr!r}")
    return result


def _flatten(cells, top, params):
    if top not in cells:
        raise ValueError(f"Unknown subcircuit {top}")
    ports = cells[top][0]
    used = set(ports) | {"vss", "vdd"}

    def visit(name, bindings, args, prefix, ancestors):
        if name in ancestors:
            raise ValueError(f"Recursive subcircuit {name}")
        if name not in cells:
            raise ValueError(f"Unknown subcircuit or unsupported model {name}")
        pins, defaults, body = cells[name]
        if len(bindings) != len(pins):
            raise ValueError(f"{name} expects {len(pins)} ports, got {len(bindings)}")
        if extra := args.keys() - defaults.keys():
            raise ValueError(f"Unknown parameters for {name}: {sorted(extra)}")
        env = {key: _value(val, {}) for key, val in defaults.items()} | args
        names = dict(zip(pins, bindings)) | {"0": "vss"}
        for inst, (nodes, model, settings) in body.items():
            for node in nodes:
                if node not in names:
                    local = prefix + node
                    if local in used:
                        raise ValueError(f"Ambiguous flattened net {local}")
                    names[node] = local
                    used.add(local)
            nets = tuple(names[n] for n in nodes)
            if model not in MODELS:
                child = {k: _value(v, env) for k, v in settings.items()}
                yield from visit(model, nets, child, prefix + inst + "_", ancestors | {name})
                continue
            kind = MODELS[model]
            # The generator redraws both junctions and extracts their areas and perimeters.
            if len(nets) != 4 or nets[-1] != BODY[kind]:
                raise ValueError(f"{prefix}{inst} needs four terminals with bulk {BODY[kind]}")
            if set(settings) - {"l", "w", "ad", "as", "pd", "ps"} or not {"l", "w"} <= settings.keys():
                raise ValueError(f"Unsupported or missing MOS parameters for {prefix}{inst}")
            if _value(settings["l"], env) != Decimal("0.15"):
                raise ValueError(f"Unsupported channel length for {prefix}{inst}")
            microns = _value(settings["w"], env)
            if microns < Decimal("0.42"):
                raise ValueError(f"{prefix}{inst} needs a width >= 420 nm")
            if microns > Decimal(MAX_WIDTH[kind] * (MAX_SPAN // min(PITCHES) + 1)) / 1000:
                raise ValueError(f"{prefix}{inst} exceeds the two-tap span even after folding")
            width = microns * 1000
            if width % 5:
                raise ValueError(f"{prefix}{inst} needs a width on the 5 nm grid")
            yield Device(kind, *nets, int(width))

    devices = tuple(visit(top, ports, {k.lower(): _value(v, {}) for k, v in params.items()}, "", set()))
    if not devices:
        raise ValueError(f"No devices in {top}")
    return ports, devices


def _fingers(dev, complementary=False):
    # Allocate any remaining grid steps one per finger so the total width is exact.
    limit = MAX_WIDTH[dev.kind]
    grid = 5
    if complementary:
        # A 10 nm PMOS step tracks each 5 nm NMOS step when a split is uneven.
        limit = MAX_COMPLEMENTARY if dev.kind == "p" else MAX_COMPLEMENTARY // 2
        grid = 10 if dev.kind == "p" else 5
    count = (dev.width - 1) // limit + 1
    steps, extra = divmod(dev.width // grid, count)
    for i in range(count):
        yield replace(dev, width=grid * (steps + (i < extra)))


def _trails(devices, rng):
    """Cover each diffusion graph with a minimum number of open trails or cycles."""
    edges = [(d.d, d.s, d) for d in devices]
    degree = Counter(n for d in devices for n in (d.d, d.s))
    # Connect every odd vertex to a temporary hub. Each excursion from the hub
    # pairs two odd ends. All-even components form separate Euler circuits.
    edges.extend((n, None, None) for n, count in degree.items() if count % 2)
    rng.shuffle(edges)
    adj = defaultdict(list)
    for i, (a, b, dev) in enumerate(edges):
        adj[a].append((i, b, dev))
        adj[b].append((i, a, dev))
    used = set()
    for start in [None, *degree]:
        stack = [(start, None)]
        circuit = []
        while stack:
            node = stack[-1][0]
            if not adj[node]:
                circuit.append(stack.pop())
            else:
                i, other, dev = adj[node].pop()
                if i not in used:
                    used.add(i)
                    stack.append((other, dev))
        for (left, _), (right, dev) in pairwise(reversed(circuit)):
            if dev is not None:
                yield dev, left, right


def _orders(devices, pitch, gap):
    rng = Random(0)
    orders = {}
    for _ in range(64):
        row = []
        for dev, left, right in _trails(devices, rng):
            share = bool(row) and row[-1].right == left
            x = 0
            if row:
                # Leave room for a step in the active mask between unlike widths.
                step = pitch if row[-1].device.width == dev.width else max(pitch, 690)
                x = row[-1].x + (step if share else gap)
            row.append(Placed(dev, x, left, right, share))
        orders[tuple(row)] = None
    return list(orders)


def _profile(row, pitch):
    taps = defaultdict(list)
    for p in row:
        taps[p.left].append(p.x - pitch // 2)
        taps[p.right].append(p.x + pitch // 2)
        taps[p.device.g].append(p.x)
    span = {n: (min(xs), max(xs)) for n, xs in taps.items() if n not in BODY.values()}
    gates = {(p.x, p.device.g) for p in row}
    return span, gates


def _rank(rows, pitch, complementary):
    """Prefer short rows, then short horizontal spans and gates that can share poly."""
    nrows, prows = rows["n"], rows["p"]
    nprofiles = [_profile(r, pitch) for r in nrows]
    pprofiles = [_profile(r, pitch) for r in prows]
    candidates = []
    for i, (ns, ng) in enumerate(nprofiles):
        for j, (ps, pg) in enumerate(pprofiles):
            if complementary and (ng != pg or any(p.device.width != 2 * n.device.width
                                                  for n, p in zip(nrows[i], prows[j], strict=True))):
                continue
            # Shift only the shorter row and stay inside the longer one's footprint.
            nw = nrows[i][-1].x if nrows[i] else 0
            pw = prows[j][-1].x if prows[j] else 0
            width = max(nw, pw)
            left = (width - nw) // pitch if nrows[i] else 0
            right = (width - pw) // pitch if prows[j] else 0
            common = [(ns[n], ps[n]) for n in ns.keys() & ps.keys()]
            fixed = sum(b-a for n, (a, b) in ns.items() if n not in ps)
            fixed += sum(b-a for n, (a, b) in ps.items() if n not in ns)
            for k in range(-left, right + 1):
                dx = k * pitch
                span = fixed + sum(max(b, d+dx) - min(a, c+dx) for (a, b), (c, d) in common)
                aligned = sum((x+dx, gate) in ng for x, gate in pg)
                candidates.append((width, span - 2*pitch*aligned, i, j, dx))
    return sorted(candidates)


@lru_cache(maxsize=1)
def _search(devices, pitch, complementary):
    """Reuse the placement search if a blocked route needs the next variant."""
    if complementary:
        nmos = Counter((d.g, 2 * d.width) for d in devices if d.kind == "n")
        pmos = Counter((d.g, d.width) for d in devices if d.kind == "p")
        if nmos != pmos:
            raise ValueError("Complementary rows need a PMOS twice as wide for each NMOS gate")
    gap = 1840 if pitch == 920 else 1150
    orders = {}
    for kind in BODY:
        fingers = [f for d in devices if d.kind == kind for f in _fingers(d, complementary)]
        if (len(fingers) - 1) * pitch > MAX_SPAN:
            raise ValueError(f"Too many {kind} fingers for a two-tap cell")
        orders[kind] = _orders(fingers, pitch, gap)
    ranked = _rank(orders, pitch, complementary)
    if not ranked:
        raise ValueError("No sampled row pair aligns all complementary gates")
    return orders, ranked


def place(path_list, subckt, params=None, *, pitch=920, variant=0, complementary=False):
    """Place a hierarchical subcircuit from the given schematic files.

    Pass dimensions in micrometres in params. Pitch sets the minimum gate
    spacing in nm. Variant zero picks the best sampled row pair, and higher
    indices cycle through the ranked alternatives. Complementary mode pairs
    every NMOS with a PMOS twice its width on a common gate column.
    """
    if not isinstance(pitch, int) or pitch not in PITCHES or not isinstance(variant, int) or variant < 0:
        raise ValueError(f"Use a pitch in {PITCHES} nm and a nonnegative integer variant")
    name = subckt.lower()
    ports, devices = _flatten(_read(path_list), name, params or {})
    origin = 1610 if pitch == 920 else 1150
    orders, ranked = _search(devices, pitch, complementary)
    _, _, i, j, dx = ranked[variant % len(ranked)]
    rows = {}
    for kind, row, shift in (("n", orders["n"][i], max(0, -dx)), ("p", orders["p"][j], max(0, dx))):
        rows[kind] = [replace(p, x=origin+shift+p.x) for p in row]
    return Placement(name, ports, devices, rows)


def phases(placement, pitch):
    """Let a tight gate array move relative to the 460 nm M1 landing grid."""
    yield placement
    if pitch < 690:
        for offset in range(10, 460, 10):
            rows = {k: [replace(p, x=p.x + offset) for p in row]
                    for k, row in placement.rows.items()}
            yield replace(placement, rows=rows)
