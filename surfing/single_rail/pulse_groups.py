"""Regroup relay loads on existing FAST and E trees using per-relay timing.

The default exchanges two loads on one tree. A fanout limit also permits
moving one load if the source still serves a relay. Score changes using the
parent's leaf delays and data arrivals. Retime the child before selecting it.
"""

from collections import Counter, defaultdict
from copy import deepcopy
from hashlib import sha256
from itertools import combinations
import json
from math import isfinite
from pathlib import Path
import re

from . import compact, map as mapper, moves, pulse_schedule, retime, screen, sizes
from . import tile_map, tile_verify


def _local(name):
    """Tile instances share the input roots but have separate dot trees."""
    match = re.match(r"d\d+_", name)
    return match.group() if match else ""


def _trees(design):
    """Trace each root through buffers and account for every control pin."""
    phases, enables = design["phases"], design.get("evaluates", [])
    roots = phases + enables
    if (not phases or len(enables) != len(phases) or len(design["banks"]) != len(phases)
            or len(set(roots)) != len(roots) or set(roots).intersection(design["inputs"])):
        raise ValueError("expected distinct FAST and E roots for each bank")
    loads = defaultdict(list)
    drivers = set(roots) | set(design["inputs"])
    cells = set()
    relays = {}
    for cell in design["cells"]:
        name, kind, pins = cell["name"], cell["type"], cell["pins"]
        output = mapper.output_pin(kind)
        if name in cells or output not in pins or pins[output] in drivers:
            raise ValueError(f"duplicate instance or invalid driver at {name}")
        cells.add(name)
        drivers.add(pins[output])
        if kind == mapper.RELAY:
            if set(pins) != {"D", "E", "FAST", "X"}:
                raise ValueError(f"missing relay pin at {name}")
            relays[name] = cell
        for pin, net in pins.items():
            if pin != output:
                loads[net].append((cell, pin))
    counts = Counter(cell["stage"] for cell in relays.values())
    if counts != {i: bank["relays"] for i, bank in enumerate(design["banks"])} or not all(counts.values()):
        raise ValueError("relay counts differ from banks")
    groups = defaultdict(lambda: defaultdict(list))
    seen = set()
    for control, ports in (("E", enables), ("FAST", phases)):
        for stage, root in enumerate(ports):
            pending = [(root, None)]
            while pending:
                net, local = pending.pop()
                if not loads[net]:
                    raise ValueError(f"unconnected pulse net {net}")
                for cell, pin in loads[net]:
                    name = cell["name"]
                    branch = _local(name)
                    if cell["stage"] != stage or (local is not None and branch != local):
                        raise ValueError(f"cross-bank or cross-dot pulse branch at {name}")
                    if cell["type"] == mapper.BUFFER and pin == "A" and set(cell["pins"]) == {"A", "X"}:
                        pending.append((cell["pins"]["X"], branch))
                    elif cell["type"] == mapper.RELAY and pin == control and local is not None:
                        seen.add((name, pin))
                        groups[stage, control, branch][net].append(name)
                    else:
                        raise ValueError(f"invalid pulse load {name}/{pin} on {net}")
    if seen != {(name, pin) for name in relays for pin in ("E", "FAST")}:
        raise ValueError("missing pulse tree or relay leaf")
    return relays, groups, {net: len(sinks) for net, sinks in loads.items()}


def _check_limit(limit):
    if limit is not None and (type(limit) is not int or limit < 1):
        raise ValueError("expected a positive fanout limit")


def regroup(design, move):
    """Apply a checked pulse move in place, keeping the buffer topology intact."""
    relays, groups, fanout = _trees(design)
    stage, pin, changes = move["stage"], move["pin"], move["changes"]
    limit = move.get("fanout_limit")
    _check_limit(limit)
    if move["kind"] != "pulse" or pin not in ("E", "FAST") or not changes:
        raise ValueError("expected a pulse move")
    updates = {}
    delta = Counter()
    leaf_sizes = {net: len(names) for leaves in groups.values() for net, names in leaves.items()}
    for change in changes:
        name, source, target = (change[key] for key in ("relay", "from", "to"))
        leaves = groups.get((stage, pin, _local(name)), {})
        if (name in updates or name not in leaves.get(source, ()) or target not in leaves
                or target == source):
            raise ValueError(f"invalid or stale pulse move at {name}/{pin}")
        updates[name] = target
        delta[source] -= 1
        delta[target] += 1
    for net, count in delta.items():
        if not count:
            continue
        if limit is None or fanout[net] + count > limit:
            raise ValueError(f"pulse fanout exceeded on {net}")
        if leaf_sizes[net] + count <= 0:
            raise ValueError(f"empty pulse leaf {net}")
    for name, target in updates.items():
        relays[name]["pins"][pin] = target


def _timing(schedule, relays, margins):
    """Keep measured D slack separate from the clock delays used to project a swap."""
    rows = {}
    for index, stage in enumerate(schedule["stages"]):
        for row in stage.get("relays", ()):
            name = row["name"]
            if name in rows or name not in relays or relays[name]["stage"] != index:
                raise ValueError(f"unexpected relay timing for {name}")
            rows[name] = row
    if rows.keys() != relays.keys() or (margins is not None and margins.keys() != rows.keys()):
        raise ValueError("expected timing for every pulse relay")
    slacks = {}
    for name, row in rows.items():
        measured = margins[name] if margins is not None else {}
        if margins is not None and not {"setup", "hold"} <= measured.keys():
            raise ValueError(f"missing setup or hold margin for {name}")
        values = {**row["slack_ps"], **measured}
        if not {"setup", "hold", "lead", "tail", "recovery"} <= values.keys() or not all(
                isfinite(value) for value in values.values()):
            raise ValueError(f"invalid pulse slack for {name}")
        slacks[name] = values
    return rows, slacks


def _project(row, donor, pin, stage, first, last, width, guard, slack):
    """Pair an unchanged D window with the target leaf's pulse edges."""
    prefixes = ("eval_",) if pin == "E" else ("rise_", "fall_", "fast_")
    changed = dict(row)
    changed.update({key: value for key, value in donor.items() if key.startswith(prefixes)})
    before = pulse_schedule._limits(row, stage, first, last, width, guard)
    after = pulse_schedule._limits(changed, stage, first, last, width, guard)
    return {key: slack[key] + before[key] - after[key] for key in slack if key in before}


def _score(slacks):
    """Combine opposing margins so moving a common phase cannot inflate the score."""
    worst = {key: min(row[key] for row in slacks)
             for key in ("setup", "hold", "lead", "tail", "recovery")}
    if "clear" in slacks[0]:
        worst["clear"] = min(row["clear"] for row in slacks)
    data = worst["hold"] + min(worst["setup"], worst.get("clear", float("inf")))
    pulse = worst["lead"] + worst["tail"] + worst["recovery"]
    return min(data, pulse), data + pulse


def _exchanges(leaves, fanout, limit):
    for left, right in combinations(sorted(leaves), 2):
        for a in sorted(leaves[left]):
            for b in sorted(leaves[right]):
                yield [(a, left, right, b), (b, right, left, a)]
        if limit is not None:
            for source, target in ((left, right), (right, left)):
                if len(leaves[source]) > 1 and fanout[target] < limit:
                    for name in sorted(leaves[source]):
                        yield [(name, source, target, min(leaves[target]))]


def options(design, schedule, limit=12, *, fanout_limit=None, margins=None):
    """Rank pulse moves within each bank and dot using a paired schedule.

    Optional margins map every relay to its measured setup and hold slack
    in ps. Clock margins and later-bank clear slack can also be supplied.
    The gain estimates local slack at fixed parent delays. A changed load,
    wire or launch into the next bank can change that estimate.
    """
    if type(limit) is not int or limit < 0:
        raise ValueError("expected a nonnegative proposal limit")
    _check_limit(fanout_limit)
    if "mapped_sha256" in schedule and schedule["mapped_sha256"] != design["sha256"]["mapped.v"]:
        raise ValueError("stale schedule")
    if len(schedule["stages"]) != len(design["banks"]):
        raise ValueError("schedule and mapping disagree on banks")
    relays, groups, fanout = _trees(design)
    rows, slacks = _timing(schedule, relays, margins)
    candidates = []
    for (index, pin, _), leaves in sorted(groups.items()):
        stage = schedule["stages"][index]
        bank = {row["name"]: slacks[row["name"]] for row in stage["relays"]}
        before = _score(list(bank.values()))
        # Identical copies can tie for the worst slack. A single local edit
        # must be able to break that tie over several search rounds.
        local = [name for names in leaves.values() for name in names]
        local_before = _score([bank[name] for name in local])
        for exchange in _exchanges(leaves, fanout, fanout_limit):
            updated = dict(bank)
            changes = []
            for name, source, target, donor in exchange:
                updated[name] = _project(rows[name], rows[donor], pin, stage, index == 0,
                                         index == len(schedule["stages"]) - 1,
                                         schedule["eval_width_ps"], schedule["guard_ps"], slacks[name])
                changes.append({"relay": name, "from": source, "to": target})
            after = _score(list(updated.values()))
            if after[0] < before[0]:
                continue
            local_after = _score([updated[name] for name in local])
            if after[0] == before[0] and local_after <= local_before:
                continue
            gain = round(local_after[0] - local_before[0], 3)
            move = dict(kind="pulse", stage=index, pin=pin, changes=changes, gain_ps=gain)
            if len(changes) == 1:
                move["fanout_limit"] = fanout_limit
            delta = tuple(round(a - b, 3) for a, b in zip(after, before))
            candidates.append((delta, gain, move))
    candidates.sort(key=lambda item: item[:2], reverse=True)
    return [move for _, _, move in candidates[:limit]]


def propose(parent, schedule, liberty, limit=12, *, fanout_limit=None, margins=None):
    """Check the parent mapping and return JSON-compatible pulse moves."""
    design, _ = moves._load(Path(parent), Path(liberty))
    return options(design, schedule, limit, fanout_limit=fanout_limit, margins=margins)


def apply(parent, out, liberty, move, *, prove=True):
    """Write a fresh pulse mapping and retain its data-path edits and area."""
    parent, out, liberty = Path(parent), Path(out), Path(liberty)
    design, original = moves._load(parent, liberty)
    source = design["sha256"]["mapped.v"]
    regroup(design, move)
    tile = design["inputs"] == tile_map.INPUTS
    report = dict(source_sha256=source, move=move)
    if not tile:
        unpadded = deepcopy(design)
        chains = moves._unpad(unpadded, original)
        report["edits"] = [dict(sink=sink, cell=mapper.PREFIX + kind, count=1)
                           for sink, chain in chains.items() for kind in chain]
        report["base_sha256"] = sha256(tile_map.netlist(unpadded).encode()).hexdigest()
        report["load_ff"] = original.get("load_ff", 1.8)
        report["skip_first"] = original.get("skip_first", False)
    out.mkdir(parents=True, exist_ok=False)
    areas = sizes.write_library(out, liberty)
    areas[mapper.RELAY] = screen.relay_area(screen.LEF)
    if tile:
        (out / "mapped.v").write_text(tile_map.netlist(design))
    else:
        source_file = parent / "source.v"
        (out / "source.v").write_text(source_file.read_text() if source_file.exists() else compact.source())
        mapper.emit(out, design)
    mapped = retime.digest(out / "mapped.v")
    design["sha256"]["mapped.v"] = mapped
    report.update(mapped_sha256=mapped,
                  area_um2=round(sum(areas[cell["type"]] for cell in design["cells"]), 6),
                  delay_area_um2=round(sum(areas[cell["type"]] for cell in design["cells"]
                                           if cell["type"] in mapper.DELAYS), 6))
    (out / "design.json").write_text(json.dumps(design, indent=2) + "\n")
    if tile:
        if prove:
            tile_verify.verify(out, out / "proof")
    else:
        (out / "balance.json").write_text(json.dumps(report, indent=2) + "\n")
        if prove:
            return moves.prove(out, liberty)
    return report
