"""Generate E and FAST distributions from the mapped relay windows."""

from collections import Counter, defaultdict
from copy import deepcopy
from math import ceil, isfinite

from . import generic_cost, generic_proof, map as mapper


def _capacity(library):
    """Estimate the fanout budget in fF and the delay of one loaded buffer.

    The E pulse needs room for the two slews before it can reach 90%.
    Reserve 200 ps of combined 20–80% slew and at most 20 ps of high-time
    loss. Use the same budget for FAST to limit the recovery penalty.
    """
    def edges(load):
        rise, up = library.delay(mapper.BUFFER, "A", 1, 1, 24, load)
        fall, down = library.delay(mapper.BUFFER, "A", 0, 0, 24, load)
        return rise, fall, up + down

    def fits(load):
        rise, fall, slew = edges(load)
        return slew <= 200 and rise - fall <= 20

    low, high = 0., 1.
    while high < 1024 and fits(high):
        low, high = high, high * 2
    while high - low > .25:
        middle = (low + high) / 2
        if fits(middle):
            low = middle
        else:
            high = middle
    rise, fall, _ = edges(low / 2)
    return low, (rise + fall) / 2


def _groups(items, fanout):
    """Split an ordered sequence into equally loaded branches."""
    if not items:
        return ()
    count = ceil(len(items) / fanout)
    return tuple(tuple(items[i * len(items) // count:(i + 1) * len(items) // count])
                 for i in range(count))


def _tree(order, delayed, fanout, branch, trunk):
    """A tuple denotes a buffer and a string denotes a relay sink."""
    early = _groups([name for name in order if name not in delayed], fanout)
    late = _groups([name for name in order if name in delayed], fanout)
    # Keep the two subtrees at the same depth before adding useful skew.
    while max(len(early), len(late)) > branch:
        early, late = _groups(early, branch), _groups(late, branch)
    roots = early + _groups(late, branch)
    if trunk or len(roots) > branch:
        roots = _groups(roots, branch)
    return roots


def _key(tree):
    """Ignore buffer names and sibling order when comparing topologies."""
    return tuple(sorted((item if isinstance(item, str) else _key(item) for item in tree),
                        key=repr))


def _parent(design):
    """Trace pulse drivers from their ports, preserving data-path buffers."""
    branches = defaultdict(list)
    sinks = defaultdict(list)
    relays = {}
    for cell in design["cells"]:
        pins = cell["pins"]
        if cell["type"] == mapper.BUFFER:
            branches[pins["A"]].append(pins["X"])
        elif cell["type"] == mapper.RELAY:
            relays[cell["name"]] = cell
            for pin in ("E", "FAST"):
                sinks[pins[pin]].append(cell["name"])

    clocks = set()

    def tree(net):
        clocks.add(net)
        return tuple(sinks[net]) + tuple(tree(child) for child in branches[net])

    roots = design["evaluates"] + design["phases"]
    trees = {root: tree(root) for root in roots}
    return relays, clocks, trees


def _profile(stage, rows, relays, loads, capacity, buffer_cap):
    """Rank relay sinks by the timing room available for a later E pulse."""
    early = "reset_first_ps" if stage else "first_ps"
    latest = max(r["settled_ps"] for r in rows)
    first = min(r[early] for r in rows)
    clear = max(r["reset_settled_ps"] for r in rows) if stage else None
    pressure = {}
    for row in rows:
        # Undo the old leaf offset. Compare D arrival times at a common
        # clock edge, including the preceding word's reset in later banks.
        setup = latest - row["settled_ps"]
        if stage:
            setup = min(setup, clear - row["reset_settled_ps"])
        pressure[row["name"]] = row[early] - first - setup

    # A leaf's load includes its wire. Use the worst per-sink estimate
    # in this bank to size each new leaf and account for routed outliers.
    fanout = {}
    wire = 0.
    for pin, field in (("E", "eval_load_ff"), ("FAST", "fast_load_ff")):
        nets = {r["name"]: relays[r["name"]]["pins"][pin] for r in rows}
        count = Counter(nets.values())
        per_sink = max(r.get(field, loads[nets[r["name"]]]) / count[nets[r["name"]]]
                       for r in rows)
        cap = generic_cost.RELAY_CAP[pin]
        wire = max(wire, per_sink - cap)
        fanout[pin] = max(1, int(capacity / max(cap, per_sink)))
    branch = max(2, int(capacity / (buffer_cap + wire)))

    # Keep slow X loads together on FAST. Their reset deadlines are
    # sensitive to even small differences in the falling edge.
    x_load = {r["name"]: r.get("x_load_ff", loads[relays[r["name"]]["pins"]["X"]])
              for r in rows}
    order = {
        "E": sorted(pressure, key=lambda name: (pressure[name], -x_load[name], name)),
        "FAST": sorted(pressure, key=lambda name: (-x_load[name], pressure[name], name)),
    }
    return order, pressure, fanout, branch


def _build(design, clocks, trees):
    """Replace the controls, leaving all data connections in their original order."""
    child = deepcopy(design)
    if "sha256" in child:
        child["sha256"].pop("mapped.v", None)
    data = [c for c in child["cells"] if c["type"] != mapper.BUFFER or c["pins"]["A"] not in clocks]
    relays = {c["name"]: c for c in data if c["type"] == mapper.RELAY}
    used = {c["name"] for c in data} | {net for c in data for net in c["pins"].values()}
    used.update(design["inputs"] + design["outputs"] + list(trees))
    buffers = defaultdict(list)
    number = 0

    def emit(parent, node, stage, pin):
        nonlocal number
        if isinstance(node, str):
            relays[node]["pins"][pin] = parent
            return
        while f"pulse_buf_{number}" in used or f"pulse_net_{number}" in used:
            number += 1
        net = f"pulse_net_{number}"
        buffers[stage].append(dict(name=f"pulse_buf_{number}", type=mapper.BUFFER, stage=stage,
                                   pins=dict(A=parent, X=net)))
        number += 1
        for item in node:
            emit(net, item, stage, pin)

    for pin, ports in (("E", design["evaluates"]), ("FAST", design["phases"])):
        for stage, root in enumerate(ports):
            for node in trees[root]:
                emit(root, node, stage, pin)
    child["cells"] = []
    for cell in data:
        child["cells"].extend(buffers.pop(cell["stage"], ()))
        child["cells"].append(cell)
    return child


def variants(design, *, liberty, limit=8, bounds=None, rc=None):
    """Yield distinct pulse trees for the compiler to rescore with new wire loads.

    Optional bounds supply the parent's paired relay timing. Optional rc
    supplies the parent's extracted wire loads. Both guide grouping only.
    Each child needs its own timing pass.
    """
    if type(limit) is not int or limit < 0:
        raise ValueError("expected a nonnegative tree limit")
    if not limit:
        return
    generic_proof.check(design)
    relays, clocks, original = _parent(design)
    if bounds is None:
        model = generic_cost.measure(design, liberty=liberty, rc=rc)
        bounds, loads, library = model.bounds, model.loads, model.lib
    else:
        loads = generic_cost.loads(design, liberty=liberty, rc=rc)
        library = generic_cost.library(liberty)
    names = [(r["name"], stage) for stage, bank in enumerate(bounds) for r in bank["relays"]]
    if (len(bounds) != len(design["banks"]) or len(names) != len(relays)
            or dict(names) != {name: c["stage"] for name, c in relays.items()}):
        raise ValueError("expected one timing row per relay in its own bank")
    capacity, step = _capacity(library)
    profiles = []
    for stage, bank in enumerate(bounds):
        rows = bank["relays"]
        fields = ("first_ps", "settled_ps", "reset_first_ps", "reset_settled_ps")
        if any(not isfinite(row[key]) for row in rows for key in fields):
            raise ValueError("expected finite relay timing and loads")
        if any(not isfinite(row[key]) or row[key] < 0 for row in rows
               for key in ("x_load_ff", "fast_load_ff", "eval_load_ff") if key in row):
            raise ValueError("expected finite nonnegative relay loads")
        profiles.append(_profile(stage, rows, relays, loads, capacity,
                                 library.caps[mapper.BUFFER, "A"]))

    # Delay a sink if a full buffer step improves its smaller data margin.
    # Try both a common FAST depth and a matching delay to protect the
    # local FAST tail. Tighter fanout leaves room for longer routed wires.
    choices = (
        ("skew", 1, False, False, 1),
        ("compact", 1, False, False, None),
        ("paired", 1, True, False, 1),
        ("guarded", .75, False, False, 1),
        ("balanced", .75, False, False, None),
        ("trunk", 1, False, True, None),
        ("paired_guarded", .75, True, False, 1),
        ("fine_skew", .75, False, False, .5),
    )
    seen = {tuple(_key(tree) for tree in original.values())}
    for label, fraction, paired, trunk, threshold in choices:
        trees = {}
        uses_skew = False
        for stage, (order, pressure, fanout, branch) in enumerate(profiles):
            late = {name for name, value in pressure.items()
                    if threshold is not None and value > threshold * step}
            if len(late) == len(pressure):
                late.clear()
            uses_skew |= bool(late)
            for pin, ports in (("E", design["evaluates"]), ("FAST", design["phases"])):
                delayed = late if pin == "E" or paired else set()
                size = max(1, int(fraction * fanout[pin]))
                trees[ports[stage]] = _tree(order[pin], delayed, size, branch, trunk)
        if threshold is not None and not uses_skew:
            continue
        key = tuple(_key(trees[root]) for root in original)
        if key in seen:
            continue
        seen.add(key)
        yield label, _build(design, clocks, trees)
        if len(seen) > limit:
            return
