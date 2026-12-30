"""Compare four-terminal MOS graphs with named external nets."""

from collections import defaultdict
from decimal import Decimal
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
SCHEMATICS = [HERE.parent / path for path in
              ("and.spice", "cells/dual.spice", "pulses/chain.spice", "io/io.spice",
               "io/fanout.spice", "fused/parity.spice", "io/sense.spice", "io/sense2.spice")]


def split(line):
    tokens = line.lower().split()
    i = next((i for i, tok in enumerate(tokens) if "=" in tok), len(tokens))
    return tokens[:i], dict(s.split("=") for s in tokens[i:])


def read(text):
    cells = {}
    for line in text.replace("\n+", " ").splitlines():
        if not line.strip() or line.startswith("*"):
            continue
        tok, params = split(line)
        if tok[0] == ".subckt":
            _, name, *pins = tok
            if name in cells:
                raise ValueError(f"Duplicate {name}")
            body = []
            cells[name] = pins, params, body
        elif tok[0] != ".ends":
            if tok[0][0] not in "xc":
                raise ValueError(line)
            body.append((tok, params))
    return cells


def value(expr, env):
    v = Decimal(1)
    for f in expr.strip("{}").split("*"):
        v *= env[f] if f in env else Decimal(f)
    return v


def flatten(cells, cell, args=None, prefix="", bindings=None):
    pins, defaults, body = cells[cell]
    env = {key: Decimal(v) for key, v in defaults.items()}
    env.update(args or {})
    names = dict(zip(pins, bindings if bindings is not None else pins, strict=True))
    names["0"] = "0"
    for tokens, params in body:
        inst, *nodes, model = tokens
        nets = tuple(names.get(k, prefix+k) for k in nodes)
        if model.startswith("sky130_fd_pr__"):
            if len(nets) != 4:
                raise ValueError(tokens)
            yield model, value(params["l"], env), value(params["w"], env), nets
        else:
            args = {k: value(v, env) for k, v in params.items()}
            yield from flatten(cells, model, args, prefix+inst+"_", nets)


def match(ref, dut, bound):
    """Match named nets and devices one-to-one, allowing source/drain exchange."""
    if len(ref) != len(dut):
        raise ValueError("Transistor count mismatch")

    def search(remaining, candidates, mapping):
        if not remaining:
            return mapping
        best = None
        for i in remaining:
            model, length, width, nets = ref[i]
            choices = []
            for j in candidates:
                if dut[j][:3] != (model, length, width):
                    continue
                d, g, s, b = dut[j][-1]
                for other in ((d, g, s, b), (s, g, d, b)):
                    nxt = mapping | dict(zip(other, nets))
                    if all(nxt[k] == v for k, v in mapping.items()) and \
                            len(set(nxt.values())) == len(nxt) and tuple(nxt[k] for k in other) == nets:
                        choices.append((j, nxt))
            if not choices:
                return None
            if best is None or len(choices) < len(best):
                index, best = i, choices
        for j, mapping in best:
            solved = search(remaining-{index}, candidates-{j}, mapping)
            if solved is not None:
                return solved
        return None

    solved = search(set(range(len(ref))), set(range(len(dut))), bound)
    if solved is None:
        raise ValueError("Extracted nets or device models, widths or lengths differ")
    return solved


def combine_parallel(devices):
    """Add widths only for equal model, length, gate, bulk and unordered diffusion nets."""
    merged = defaultdict(Decimal)
    for model, length, width, (d, g, s, b) in devices:
        merged[model, length, min(d, s), g, max(d, s), b] += width
    return [(m, l, width, (d, g, s, b))
            for (m, l, d, g, s, b), width in merged.items()]


def reference(name, model, args):
    source = read("\n".join(p.read_text() for p in SCHEMATICS))
    if name == "smaj_footer":
        source.update(read((HERE.parent / "cells/balanced/majority.spice").read_text()))
        model = "smaj"
    if name == "sxor3_keep":
        source.update(read((HERE.parent / "fused/keeper.spice").read_text()))
        model = "sxor3"
    if name.endswith(("_2x", "_3x")):
        copies = int(name[-2])
        pins = source[model][0]
        params = {"wn": str(args["wn"])}
        source[name] = pins, {}, [([f"x{i}", *pins, model], params) for i in range(copies)]
        model, args = name, {}
    return source[model][0], list(flatten(source, model, args))


def extracted(name, text, args=None, model=None, as_name=None):
    pins, expected = reference(name, model or name, args)
    layout = read(text)
    devices = [dev for dev in layout[name][2] if dev[0][0].startswith("x")]
    caps = [tok for tok, _ in layout[name][2] if tok[0].startswith("c")]
    layout[name] = [], {}, devices
    bind = {pin: pin for pin in pins} | {"vss": "0"}
    mapping = match(combine_parallel(expected),
                    combine_parallel(flatten(layout, name)), bind)
    lines = [" ".join([".subckt", as_name or name, *pins])]
    for tokens, params in devices:
        inst, *nets, model = tokens
        if set(params) != {"l", "w", "as", "ps", "ad", "pd"}:
            raise ValueError(tokens)
        lines.append(" ".join([inst.upper(), *(mapping[k] for k in nets), model,
                               *(f"{k}={v}" for k, v in params.items())]))
    total = defaultdict(Decimal)
    for inst, a, b, cap in caps:
        if cap == "0":
            continue
        if not re.fullmatch(r"[0-9.]+f", cap):
            raise ValueError(cap)
        a, b = mapping[a], mapping[b]
        lines.append(" ".join((inst.upper(), a, b, cap)))
        total[a] += Decimal(cap[:-1])
        total[b] += Decimal(cap[:-1])
    lines.append(".ends\n")
    return "\n".join(lines), len(devices), {k: float(total[k]) for k in sorted(total)}
