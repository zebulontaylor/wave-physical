"""Expand the X instances and lumped loads in a surfing tile deck."""

from collections import Counter, defaultdict
from functools import lru_cache
from math import isfinite
import re


def value(expr, params):
    """Width expressions in the surfing cells are constants, parameters or products."""
    v = 1.
    for factor in expr.strip("{}").split("*"):
        v *= params[factor] if factor in params else float(factor)
    if v <= 0 or not isfinite(v):
        raise ValueError(f"Invalid dimension {expr}")
    return v


def split(line):
    words = line.lower().split()
    p = next((i for i, w in enumerate(words) if "=" in w), len(words))
    params = dict(w.split("=") for w in words[p:])
    return words[:p], params


class Library:
    def __init__(self, sources):
        self.cells = {}
        for text in sources:
            name = None
            for line in re.sub(r"\n\+", " ", text).lower().splitlines():
                line = line.strip()
                if not line or line.startswith("*"):
                    continue
                if line.startswith(".subckt "):
                    words, defaults = split(line)
                    name = words[1]
                    if name in self.cells:
                        raise ValueError(f"Duplicate subcircuit {name}")
                    body = []
                    self.cells[name] = len(words)-2, defaults, body
                elif line.startswith(".ends"):
                    name = None
                elif name == "link" and line == "cwire p 0 1f":
                    # GasP adds wire load inside each link. Only dummy capacitors
                    # need separate placement sites.
                    continue
                elif name and line.startswith("x"):
                    body.append(line)
                else:
                    raise ValueError(f"Unexpected cell element {line}")

    def expand(self, line, parent=None):
        words, args = split(line)
        name = words[-1]
        args = tuple(sorted((k, value(expr, parent or {})) for k, expr in args.items()))
        return name, self.devices(name, len(words)-2, args)

    @lru_cache(maxsize=256)
    def devices(self, name, pins, overrides):
        arity, defaults, body = self.cells[name]
        if pins != arity or dict(overrides).keys() - defaults.keys():
            raise ValueError(f"Invalid {name} instance")
        params = {k:value(v, {}) for k, v in defaults.items()}
        params.update(overrides)
        if name in ("ndev", "pdev"):
            # The staged deck uses the same W and L on shared BSIM cards.
            words, args = split(body[0])
            if (len(body) != 1 or words[-1] != f"sky130_fd_pr__{name[0]}fet_01v8"
                    or args["l"] != "0.15" or args["w"] != "{w}"
                    or {"m", "mult", "nf"} & args.keys()):
                raise ValueError("Unexpected primitive geometry")
            return ((name[0], params["w"]),)
        return tuple(device for x in body for device in self.expand(x, params)[1])


def inventory(deck, lib, graph=None, hd=None):
    """Keep both rails, the tree and its dummy loads. Ignore the stimulus and directives."""
    cells = Counter()
    caps = defaultdict(list)
    pins = {}
    instances = set()
    for line in deck.lower().split(".control")[0].splitlines()[1:]:
        line = line.strip()
        if not line or line[0] in ".*v+":
            continue
        words = line.split()
        ident = words[0]
        if ident in instances:
            raise ValueError(f"Duplicate element {ident}")
        instances.add(ident)
        if line.startswith("x") and hd is not None and words[-1] in hd:
            hd[words[-1]] += 1
        elif hd is not None and ident.startswith("cclk") and words[3].endswith("p"):
            caps["clock_wire"].append(1000*value(words[3][:-1], {}))
        elif line.startswith("x"):
            name, devices = lib.expand(line)
            if name == "inv":
                if ident.startswith(("xb", "xf")):
                    name = "spine_inv"
                elif ident.startswith("xp"):
                    name = "tree_inv"
                else:
                    raise ValueError(f"Unknown inverter {line}")
            cells[name, devices] += 1
            pins[ident] = words[1:]
        elif line.startswith("c"):
            if len(words) != 4 or words[2] != "0" or not words[3].endswith("f"):
                raise ValueError(f"Unexpected capacitance {line}")
            cap = value(words[3][:-1], {})
            if ident.startswith("cpad"):
                group = "tree_pad"
            elif ident.startswith("cbal"):
                group = "data_pad"
            elif ident.startswith("cq"):
                group = "q_load"
            elif hd is not None and ident.startswith("claunch"):
                group = "launch_wire"
            elif hd is not None and ident.startswith("cout"):
                group = "output_load"
            elif ident.startswith("cwirep"):
                group = "tree_leaf" if re.search(r"l\d+p\d+[ab]$", ident) else "tree_branch"
            elif re.fullmatch(r"cwire[tn]\d+", ident):
                group = "data_wire"
            elif re.fullmatch(r"cf(?:neg|clk)?\d+|cb\d+_\w+", ident) and cap >= 1:
                group = "spine_wire"
                if cap > 1:
                    caps["spine_pad"].append(cap-1)
                    cap = 1
            elif graph is None and ident[-1] in "tf" and words[1] == ident[1:]:
                group = "data_wire"
            else:
                raise ValueError(f"Unclassified load {line}")
            caps[group].append(cap)
        elif not line.startswith("rp"):
            raise ValueError(f"Uncounted circuit element {line}")

    if graph is None:
        return cells, dict(caps)

    def check(ident, expected):
        if pins.get(ident) != expected.split():
            raise ValueError(f"Deck disagrees with graph at {ident}")

    bits = graph.get("input_bits", graph["inputs"])
    copies = defaultdict(list)
    for pin, bit in zip(graph["inputs"], bits, strict=True):
        copies[bit].append(pin)
    for i, group in copies.items():
        suffix = "" if len(group) == 1 else str(len(group))
        rails = " ".join(f"t{j} n{j}" for j in group)
        check(f"xtx{i}", f"d{i} f{group[0]} {rails} vdd surf_tx{suffix}")
    for node in graph["nodes"]:
        i = node["id"]
        args = " ".join(f"t{x} n{x}" for x in node["args"])
        check(f"xg{i}", f"{args} f{i} t{i} n{i} vdd {node['op']}")
    for j, i in enumerate(graph["outputs"]):
        check(f"xrx{j}", f"t{i} n{i} clear q{j} vdd surf_rx")
    return cells, dict(caps)
