"""Schedule a fixed SKY130 dot graph, then pipeline the replicated tile."""

from collections import defaultdict
from graphlib import TopologicalSorter

from scipy.optimize import linprog
from scipy.sparse import coo_matrix

PREFIX = "sky130_fd_sc_hd__"
FF = PREFIX + "dfxtp_1"

# Rounded TT delay estimates in ps, guided by output arrival increments
# in the uncut tile. Actual clock and data paths require a fresh route.
LOGIC_PS = dict(and2_1=250, nand2_1=180, nor2_1=200, xor2_1=250, xnor2_1=230,
                a22oi_1=205, o22ai_1=205)
LAUNCH_PS, MID_PS, SETUP_PS = 720, 410, 120


def nets(module):
    """Index each single-output gate and its data pins by net number."""
    source, sinks = {}, defaultdict(list)
    for name, gate in module["cells"].items():
        for pin, (bit,) in gate["connections"].items():
            if pin == "CLK":
                continue
            if gate["port_directions"][pin] == "output":
                if bit in source:
                    raise ValueError(f"multiple drivers of {bit}")
                source[bit] = name
            else:
                sinks[bit].append((name, pin))
    return source, sinks


def schedule(module, cycles, extra_ps=0):
    """Minimize unique delayed nets at the shortest modeled stage period.

    Each stage index s and last consumer index t is an integer potential.
    Every dependency u -> v requires s(v) >= s(u) and t(u) >= s(v).
    For any path whose total delay exceeds the budget, its endpoints
    must be in different stages. These are all difference constraints,
    so integral bounds give an integral optimum at an LP vertex.
    """
    if type(cycles) is not int or cycles < 2:
        raise ValueError("expected at least two cycles")
    source, sinks = nets(module)
    cells = module["cells"]
    preds = {name: set() for name in cells}
    for bit, origin in source.items():
        for name, _ in sinks[bit]:
            preds[name].add(origin)
    graph = {name: sorted(inputs) for name, inputs in preds.items()}
    order = list(TopologicalSorter(graph).static_order())
    ix = {name: i for i, name in enumerate(order)}
    count = len(order)
    bounds = []
    delay, paths = {}, {}
    outputs = set(module["ports"]["sum"]["bits"])
    for name in order:
        cell = cells[name]
        kind = cell["type"]
        if kind == FF:
            capture = cell["connections"]["Q"][0] in outputs
            fixed = cycles - 1 if capture else 0
            bounds.append((fixed, fixed))
            delay[name] = 0 if capture else LAUNCH_PS - MID_PS
        else:
            # Keep every partial product adjacent to the shared launches.
            first = all(cells[p]["type"] == FF for p in preds[name])
            bounds.append((0, 0 if first else cycles - 1))
            delay[name] = LOGIC_PS[kind.removeprefix(PREFIX)]
            if not first and kind.endswith("nand2_1"):
                delay[name] = 100
            if name in {source[p] for p in outputs}:
                raise ValueError("unregistered output")
        paths[name] = {name: delay[name]}
        for p in sorted(preds[name]):
            for start, cost in paths[p].items():
                paths[name][start] = max(paths[name].get(start, 0), cost + delay[name])

    def constraints(budget):
        for v in order:
            for p in sorted(preds[v]):
                yield ix[p], ix[v], 0
                yield ix[v], count + ix[p], 0
            yield ix[v], count + ix[v], 0
            for start, cost in paths[v].items():
                if cost > budget:
                    yield ix[start], ix[v], 1

    def fits(budget):
        earliest = [lo for lo, _ in bounds]
        for a, b, gap in constraints(budget):
            if b < count:
                earliest[b] = max(earliest[b], earliest[a] + gap)
                if earliest[b] > bounds[b][1]:
                    return False
        return True

    lo, hi = max(delay.values()), sum(delay.values())
    while lo < hi:
        pivot = (lo + hi) // 2
        if fits(pivot):
            hi = pivot
        else:
            lo = pivot + 1
    if type(extra_ps) is not int or extra_ps < 0:
        raise ValueError("expected a nonnegative stage allowance")
    lo += extra_ps
    rows = list(constraints(lo))
    matrix = coo_matrix(([1, -1] * len(rows),
                         ([i for i in range(len(rows)) for _ in range(2)],
                          [x for a, b, _ in rows for x in (a, b)])),
                        shape=(len(rows), count * 2))
    result = linprog([-1] * count + [1] * count, A_ub=matrix,
                     b_ub=[-gap for _, _, gap in rows],
                     bounds=bounds + [(0, cycles - 1)] * count, method="highs-ds")
    if not result.success or any(abs(x - round(x)) > 1e-6 for x in result.x):
        raise ValueError(f"no integral schedule for {cycles} cycles")
    stage = {n: round(result.x[i]) for n, i in ix.items()}
    estimate = [MID_PS + SETUP_PS] * cycles
    for v in order:
        cost = max(cost for start, cost in paths[v].items() if stage[start] == stage[v])
        estimate[stage[v]] = max(estimate[stage[v]], MID_PS + cost + SETUP_PS)
    if max(estimate) > lo + MID_PS + SETUP_PS:
        raise ValueError("stage timing does not match the optimum")
    return stage, estimate, round(result.fun)


def insert(tile, schedule, cycles):
    """One shift chain per net feeds every required consumer age."""
    cells, names = tile["cells"], tile["netnames"]
    source, sinks = nets(tile)
    stage = {name: schedule[name[3:]] for name in cells}
    last = max(bit for net in names.values() for bit in net["bits"])
    widths = [64] + [0] * (cycles - 1) + [40]
    for bit, driver in sorted(source.items()):
        loads = sinks[bit]
        here = stage[driver]
        if any(stage[n] < here for n, _ in loads):
            raise ValueError(f"backward edge from {driver}")
        d = bit
        for age in range(here + 1, max((stage[n] for n, _ in loads), default=here) + 1):
            name = f"m{age}_{widths[age]}"
            widths[age] += 1
            last += 1
            cells[name] = dict(hide_name=0, type=FF, parameters={}, attributes={},
                               port_directions=dict(CLK="input", D="input", Q="output"),
                               connections=dict(CLK=tile["ports"]["clk"]["bits"], D=[d], Q=[last]))
            names[name + "_q"] = dict(hide_name=0, bits=[last], attributes={})
            for sink, pin in loads:
                if stage[sink] == age:
                    cells[sink]["connections"][pin] = [last]
            d = last
    return widths
