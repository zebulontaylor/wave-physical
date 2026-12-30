"""Propose and apply local data edits to a single-rail dot.

Use the paired scheduler's relay slacks to choose cones. Each proposal is
one JSON-compatible edit. Recompute timing on the child before ranking it.
For a sweep, pass prove=False to apply and call prove on selected children.
"""

from collections import defaultdict
from copy import deepcopy
from hashlib import sha256
from itertools import combinations, islice, zip_longest
import json
from pathlib import Path

from . import balance, compact, lean_pad, map as mapper, retime, rewrite, screen, sizes


SHORT = "clkdlybuf4s25_1"
LONG = "dlygate4sd3_1"
COMPOUND = {"a22oi_1", "o22ai_1"}


def _load(folder, liberty):
    design = json.loads((folder / "design.json").read_text())
    mapped = folder / "mapped.v"
    hashes = design["sha256"]
    if liberty.name != mapper.TT or any(
            hashes.get(path.name) != retime.digest(path) for path in (mapper.RTL, liberty, mapped)):
        raise ValueError("mapping, RTL or TT library hash mismatch")
    ports = design["inputs"] + design["phases"] + design["evaluates"]
    if mapped.read_text() != mapper.verilog("dot4_sr", ports, design["outputs"], design["cells"]):
        raise ValueError("design.json differs from mapped.v")
    if len({c["name"] for c in design["cells"]}) != len(design["cells"]):
        raise ValueError("duplicate instance")
    path = folder / "balance.json"
    report = json.loads(path.read_text()) if path.exists() else {}
    if path.exists() and report.get("mapped_sha256") != hashes["mapped.v"]:
        raise ValueError("stale balance report")
    return design, report


def _unpad(design, report):
    """Keep a delay chain on its sink pin across pin swaps and gate rewrites."""
    count = sum(c["type"] in mapper.DELAYS for c in design["cells"])
    chains = {sink: [kind.removeprefix(mapper.PREFIX) for kind in chain]
              for sink, chain in lean_pad.unpad(design).items()}
    if sum(map(len, chains.values())) != count:
        raise ValueError("expected distinct branch delays on each sink")
    if report:
        expected = defaultdict(list)
        for edit in report["edits"]:
            if type(edit["count"]) is not int or edit["count"] < 1:
                raise ValueError("invalid delay count")
            expected[edit["sink"]].extend([edit["cell"].removeprefix(mapper.PREFIX)] * edit["count"])
        if expected != chains:
            raise ValueError("balance plan disagrees with delay chains")
        # Preserve the original edit order so unchanged chains keep their names.
        chains = dict(expected)
    retime.check_sinks(design, chains)
    return chains


def _data(cell):
    if cell["type"] == mapper.RELAY:
        return {"D": cell["pins"]["D"]}
    output = mapper.output_pin(cell["type"])
    return {pin: net for pin, net in cell["pins"].items() if pin != output}


def _index(design):
    """Index unpadded data paths, stopping at each relay boundary."""
    gates, drivers = {}, {}
    loads = defaultdict(list)
    depth = dict.fromkeys(design["inputs"], 0)
    stage = dict.fromkeys(design["inputs"], 0)
    banks = [dict(depth=0, relays=0) for _ in design["phases"]]
    for cell in design["cells"]:
        name, kind = cell["name"], cell["type"]
        if kind == mapper.BUFFER and not name.startswith("g"):
            continue
        pins = _data(cell)
        for pin, src in pins.items():
            loads[src].append(f"{name}/{pin}")
        net = cell["pins"][mapper.output_pin(kind)]
        if net in depth or any(stage.get(src) != cell["stage"] for src in pins.values()):
            raise ValueError(f"invalid data path at {name}")
        bank = banks[cell["stage"]]
        stage[net] = cell["stage"]
        if kind == mapper.RELAY:
            bank["relays"] += 1
            depth[net] = 0
            stage[net] += 1
        else:
            gates[name] = cell
            drivers[net] = cell
            depth[net] = 1 + max(depth[src] for src in pins.values())
            bank["depth"] = max(bank["depth"], depth[net])
    if any(stage.get(net) != len(banks) for net in design["outputs"]):
        raise ValueError("expected every result on a final relay")
    return gates, drivers, loads, depth, banks


def _pairs(cell):
    """A22OI and O22AI allow a swap within either pair or of both pairs."""
    kind = sizes.BASE.get(cell["type"], cell["type"])
    if kind in COMPOUND:
        return [("A1", "A2"), ("B1", "B2"), ("A1", "B1", "A2", "B2")]
    if kind == "maj3_1":
        return list(combinations("ABC", 2))
    if kind in {"and2_1", "nand2_1", "nor2_1", "xor2_1", "xnor2_1"}:
        return [("A", "B")]
    return []


def _cone(relay, drivers, depth):
    """Visit the deeper input first and return each shared gate once."""
    seen = set()
    stack = [(relay["pins"]["D"], relay["name"] + "/D")]
    while stack:
        net, sink = stack.pop()
        if net in seen or net not in drivers:
            continue
        seen.add(net)
        gate = drivers[net]
        yield gate, sink
        inputs = sorted(_data(gate).items(), key=lambda item: depth[item[1]])
        stack.extend((src, gate["name"] + "/" + pin) for pin, src in inputs)


def _rewrites(circuit, gate, depth, padded):
    """Try a later operand on the final XOR and a dedicated carry term."""
    if rewrite.kind(gate) not in COMPOUND:
        return
    adder = circuit.match(gate)
    if not adder:
        return
    # Rewrites may remove helper gates and replace the carry with a gate
    # that has different pins. These chains have no corresponding sink.
    if any(cell["name"] in padded for cell in adder.helpers):
        return
    if gate["name"] not in padded and circuit.preceding(adder):
        yield "lookahead"
    a, b, c = (depth[net] for net in adder.operands)
    if max(a, b) > c:
        yield "swap_a" if a > b else "swap_b"
    if not adder.helpers:
        yield "split"
    if gate["name"] not in padded:
        yield "majority_neg" if adder.products else "majority"


def _pad_moves(relays, chains, late, hold, drivers, depth):
    """Delay a shallow branch when a whole-cone delay risks late arrival."""
    for name in sorted(relays, key=lambda n: (min(late[n], hold[n]), n)):
        sink = name + "/D"
        if hold[name] < late[name]:
            gate = drivers.get(relays[name]["pins"]["D"])
            if gate:
                inputs = _data(gate)
                pin = min(inputs, key=lambda p: depth[inputs[p]])
                if depth[inputs[pin]] < max(depth[src] for src in inputs.values()):
                    sink = gate["name"] + "/" + pin
            yield dict(kind="pad", target=sink, chain=chains.get(sink, []) + [SHORT])
        elif sink in chains:
            yield dict(kind="pad", target=sink, chain=chains[sink][:-1])
    for sink, chain in chains.items():
        if chain[-2:] == [SHORT, SHORT]:
            replacement = chain[:-2] + [LONG]
        else:
            replacement = chain[:-1] + [SHORT if chain[-1] == LONG else LONG]
        yield dict(kind="pad", target=sink, chain=replacement)


def _carry_sizes(relay, drivers, loads, depth):
    """Try sizing a loaded carry chain together before rechecking its inputs."""
    net = relay["pins"]["D"]
    changes = []
    while net in drivers:
        gate = drivers[net]
        if rewrite.kind(gate) in COMPOUND and len(loads[net]) > 1:
            alternatives = sizes.SIZES[rewrite.kind(gate)]
            if gate["type"] != alternatives[0]:
                changes.append(dict(kind="size", target=gate["name"], cell=alternatives[0]))
        net = max(_data(gate).values(), key=depth.get)
    if len(changes) > 1:
        return dict(kind="batch", moves=changes)


def propose(parent, schedule, liberty, limit=12):
    """Interleave edit families, prioritizing the tightest data windows."""
    if type(limit) is not int or limit < 0:
        raise ValueError("expected a nonnegative proposal limit")
    design, report = _load(Path(parent), Path(liberty))
    if "mapped_sha256" in schedule and schedule["mapped_sha256"] != design["sha256"]["mapped.v"]:
        raise ValueError("stale schedule")
    chains = _unpad(design, report)
    _, drivers, loads, depth, _ = _index(design)
    relays = {c["name"]: c for c in design["cells"] if c["type"] == mapper.RELAY}
    rows = [(i, row) for i, stage in enumerate(schedule["stages"]) for row in stage["relays"]]
    slacks = {row["name"]: row["slack_ps"] for _, row in rows}
    if (len(rows) != len(relays) or slacks.keys() != relays.keys()
            or any(relays[row["name"]]["stage"] != i for i, row in rows)):
        raise ValueError("schedule and mapping disagree on relays")
    late = {name: min(row["setup"], row.get("clear", float("inf"))) for name, row in slacks.items()}
    hold = {name: row["hold"] for name, row in slacks.items()}
    order = sorted(relays, key=lambda name: (late[name], hold[name], name))
    edits = {kind: [] for kind in ("size", "swap", "pad", "rewrite", "duplicate")}
    edits["pad"].extend(_pad_moves(relays, chains, late, hold, drivers, depth))
    circuit = rewrite.Circuit(design)
    padded = {sink.split("/")[0] for sink in chains}
    visited = set()
    chains_seen = set()
    for relay in order:
        batch = _carry_sizes(relays[relay], drivers, loads, depth)
        if batch:
            targets = tuple(edit["target"] for edit in batch["moves"])
            if targets not in chains_seen:
                edits["size"].append(((late[relay], -1, 0, hold[relay]), batch))
                chains_seen.add(targets)
        # Within a cone, visit shared drivers before single-load gates.
        # Alternate cones with equal slack so a small budget covers both.
        candidates = []
        for gate, sink in _cone(relays[relay], drivers, depth):
            name = gate["name"]
            if name in visited:
                continue
            visited.add(name)
            candidates.append((gate, sink))
        candidates.sort(key=lambda item: -len(loads[rewrite.output(item[0])]))
        for rank, (gate, sink) in enumerate(candidates):
            name, kind, pins = gate["name"], gate["type"], gate["pins"]
            priority = (late[relay], rank, hold[relay])
            base = sizes.BASE.get(kind, kind)
            for level, cell in enumerate((base, *sizes.SIZES.get(base, ()))):
                if cell != kind:
                    # Prefer moderate drive changes on several gates over one large cell.
                    edits["size"].append(((late[relay], level, rank, hold[relay]),
                                          dict(kind="size", target=name, cell=cell)))
            for pair in _pairs(gate):
                if any(pins[a] != pins[b] for a, b in zip(pair[::2], pair[1::2])):
                    difference = max(abs(depth[pins[a]] - depth[pins[b]])
                                     for a, b in zip(pair[::2], pair[1::2]))
                    edits["swap"].append(((*priority, len(pair), -difference),
                                          dict(kind="swap", target=name, pins=list(pair))))
            for option in _rewrites(circuit, gate, depth, padded):
                # Bypassing a matched carry can shorten more than one level.
                priority_rewrite = (late[relay], option != "lookahead", rank, hold[relay])
                edits["rewrite"].append((priority_rewrite, dict(kind="rewrite", target=name, option=option)))
            sinks = loads[pins[mapper.output_pin(kind)]]
            if len(sinks) > 1:
                edits["duplicate"].append((priority, dict(kind="duplicate", target=name, sink=sink)))
    for kind in ("size", "swap", "rewrite", "duplicate"):
        edits[kind] = [move for _, move in sorted(edits[kind], key=lambda item: item[0])]
    choices = (move for batch in zip_longest(*edits.values()) for move in batch if move)
    return list(islice(choices, limit))


def _edit(design, chains, move):
    op, target = move["kind"], move["target"]
    if op == "pad":
        retime.check_sinks(design, [target])
        chain = move["chain"]
        if not isinstance(chain, list) or any(kind not in mapper.DELAYS for kind in chain):
            raise ValueError("invalid delay chain")
        if chain == chains.get(target, []):
            raise ValueError("unchanged delay chain")
        if chain:
            chains[target] = chain
        else:
            del chains[target]
        return
    gates, _, loads, _, _ = _index(design)
    if target not in gates:
        raise ValueError(f"expected a data gate at {target}")
    gate = gates[target]
    kind, pins = gate["type"], gate["pins"]
    if op == "swap":
        pair = tuple(move["pins"])
        if pair not in _pairs(gate):
            raise ValueError(f"invalid pin swap at {target}")
        for a, b in zip(pair[::2], pair[1::2]):
            pins[a], pins[b] = pins[b], pins[a]
    elif op == "size":
        base = sizes.BASE.get(kind, kind)
        replacement = move["cell"]
        if replacement == kind or replacement not in (base, *sizes.SIZES.get(base, ())):
            raise ValueError(f"invalid size at {target}")
        gate["type"] = replacement
    elif op == "duplicate":
        cells = design["cells"]
        output = mapper.output_pin(kind)
        sinks = loads[pins[output]]
        sink = move["sink"]
        if len(sinks) < 2 or sink not in sinks:
            raise ValueError(f"expected shared driver at {target} for {sink}")
        index = 1 + max((int(name[1:]) for name in gates if name[1:].isdigit()), default=0)
        load, pin = sink.split("/")
        consumer = next(c for c in cells if c["name"] == load)
        copy = dict(gate, name=f"g{index}", pins={**pins, output: f"n{index}"})
        cells.insert(cells.index(gate) + 1, copy)
        consumer["pins"][pin] = copy["pins"][output]
    elif op == "rewrite":
        design.update(rewrite.apply(design, {target: move["option"]}))
    else:
        raise ValueError(f"unknown move {op}")


def _verify(out, liberty, design, report, unpadded):
    mapper.prove(out, design, liberty)
    if "stages" not in report and report:
        after = retime.timing(design, report, liberty)
        before = retime.timing(unpadded, report, liberty)
        report["stages"] = [dict(stage=i, before=a, after=b) for i, (a, b) in
                            enumerate(zip(before, after, strict=True))]
        (out / "balance.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def prove(out, liberty):
    """Recheck the selected netlist, its delay plan and collapsed arithmetic."""
    out, liberty = Path(out), Path(liberty)
    design, report = _load(out, liberty)
    unpadded = deepcopy(design)
    _unpad(unpadded, report)
    banks = _index(unpadded)[-1]
    if [bank["relays"] for bank in banks] != [bank["relays"] for bank in design["banks"]]:
        raise ValueError("relay counts differ from the mapping")
    return _verify(out, liberty, design, report, unpadded)


def apply(parent, out, liberty, move, *, prove=True):
    """Emit one fresh mapping and its pad inventory, retaining the clock trees."""
    parent, out, liberty = Path(parent), Path(out), Path(liberty)
    design, original = _load(parent, liberty)
    source_hash = design["sha256"]["mapped.v"]
    chains = _unpad(design, original)
    changes = move["moves"] if move["kind"] == "batch" else [move]
    if not changes:
        raise ValueError("empty edit batch")
    for change in changes:
        _edit(design, chains, change)
    retime.check_sinks(design, chains)
    _, _, _, _, banks = _index(design)
    design["banks"] = banks
    design["depth_limit"] = max(b["depth"] for b in banks)
    edits = [dict(sink=sink, cell=mapper.PREFIX + kind, count=1)
             for sink, chain in chains.items() for kind in chain]
    out.mkdir(parents=True, exist_ok=False)
    source = parent / "source.v"
    (out / "source.v").write_text(source.read_text() if source.exists() else compact.source())
    areas = sizes.write_library(out, liberty)
    unpadded = deepcopy(design) if prove else None
    controls = design["phases"] + design["evaluates"]
    base = mapper.verilog("dot4_sr", design["inputs"] + controls, design["outputs"], design["cells"])
    balance.insert(design, edits)
    mapper.emit(out, design)
    mapped = retime.digest(out / "mapped.v")
    if mapped == source_hash:
        raise ValueError("move left the mapping unchanged")
    design["sha256"]["mapped.v"] = mapped
    areas[mapper.RELAY] = screen.relay_area(screen.LEF)
    report = dict(base_sha256=sha256(base.encode()).hexdigest(), mapped_sha256=mapped,
                  source_sha256=source_hash,
                  move=move, edits=edits,
                  load_ff=original.get("load_ff", 1.8), skip_first=False,
                  area_um2=round(sum(areas[c["type"]] for c in design["cells"]), 6),
                  delay_area_um2=balance.delay_area(dict(edits=edits)))
    if "clock_rewire" in original:
        report["clock_rewire"] = original["clock_rewire"]
    for name, data in (("design", design), ("balance", report)):
        (out / f"{name}.json").write_text(json.dumps(data, indent=2) + "\n")
    return _verify(out, liberty, design, report, unpadded) if prove else report
