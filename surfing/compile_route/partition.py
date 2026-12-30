"""Bisect the data-flow graph into area-balanced regions with a low wire cut."""

import json
from collections import Counter
from copy import deepcopy
from hashlib import sha256
from math import isfinite
from pathlib import Path
from random import Random

from surfing.compile_rc import Scorer, net_cost, score
from surfing.grouping.place import Rows
from surfing.pack_rows.place import DX
from surfing.wires.report import digest, extract, group

from . import execute
from .optimizer import Sites, _sweep
from .planner import legal
from .spread import GridCosts, pressure


def links(layout):
    """Couple arithmetic loads, launch aliases and shared timing leaves."""
    graph = {k: Counter() for k in sorted(layout.instances)}
    for net, pins in layout.graph["nets"].items():
        if len(pins) < 2:
            continue
        role = group(net)
        if role not in ("data", "input", "leaf", "branch"):
            continue
        drivers = [p.split(":")[0] for p, d in pins.items() if d == "output"]
        sinks = sorted({p.split(":")[0] for p, d in pins.items() if d == "input"})
        edges = (
            [(k, j, 0.7) for i, k in enumerate(sinks) for j in sinks[:i]]
            if role == "input"
            else [(drivers[0], k, {"data": 1.0, "leaf": 0.21, "branch": 0.8}[role]) for k in sinks]
        )
        for a, b, w in edges:
            graph[a][b] += w
            graph[b][a] += w
    return graph


def spectral(keys, graph, mass, rng):
    """Apply diffusion to find a smooth nonconstant labeling of the induced graph."""
    index = {k: i for i, k in enumerate(keys)}
    matrix = [[(index[j], w) for j, w in graph[k].items() if j in index] for k in keys]
    degree = [max(1.0, sum(w for _, w in row)) for row in matrix]
    vector = [rng.uniform(-1.0, 1.0) for k in keys]
    for _ in range(36):
        mean = sum(vector) / len(vector)
        vector = [v - mean for v in vector]
        vector = [
            v + 0.66 * sum((vector[j] - v) * w for j, w in row) / d
            for v, row, d in zip(vector, matrix, degree)
        ]
    rank = sorted(range(len(keys)), key=lambda i: vector[i])
    total = sum(mass[k] for k in keys)
    used, cut = 0, 0
    seen = set()
    best = None
    for r, i in enumerate(rank[:-1]):
        cut += sum(-w if j in seen else w for j, w in matrix[i])
        used += mass[keys[i]]
        seen.add(i)
        balance = abs(used / total - 0.5)
        penalty = (cut + 1) * (1 + 15 * balance**2) + total * max(0, balance - 0.09)
        trial = penalty, r + 1
        if best is None or trial < best:
            best = trial
    order = [keys[i] for i in rank]
    return best[0], order[: best[1]], order[best[1] :]


def blocks(layout, seed):
    """Bisect the weighted graph into regions of up to 24 movable cells."""
    rows = Rows(layout)
    mass = {k: w // DX + 2 for k, w in rows.width.items()}
    graph = links(layout)
    rng = Random(seed)

    def cut(keys):
        if len(keys) <= 24:
            yield keys
            return
        _, a, b = min(spectral(keys, graph, mass, rng) for _ in range(2))
        yield from cut(a)
        yield from cut(b)

    return list(cut(sorted(layout.instances.keys() - layout.fixed)))


def summary(layout):
    """Use R(C/2 + 3 fF) as a wire delay proxy, including one receiver."""
    rows = Scorer(layout).rows()
    kinds = {n: group(n) for n in rows}
    groups = {}
    for family in sorted(set(kinds.values())):
        members = [n for n in kinds if kinds[n] == family]
        numbers = {}
        for key in ("cap_ff", "max_res_ohm", "wire_delay_ps"):

            def metric(n, key=key):
                r = rows[n]
                return r[key] if key in r else r["max_res_ohm"] * (3 + r["cap_ff"] / 2) / 1000

            ordered = sorted((metric(n), n) for n in members)
            peak, n = ordered[-1]
            numbers[key] = {
                "maximum": round(peak, 5),
                "worst": n,
                "p95": round(ordered[int(0.95 * (len(ordered) - 1))][0], 5),
            }
        groups[family] = numbers
    return {"pressure": pressure(layout), "estimate": score(layout), "families": groups}


DETOUR_RATIO = 1.35


def detour_weight(measured_ff, estimated_ff, peak_ff):
    """Prefer wires exceeding both their own estimate and the class maximum."""
    ratio = measured_ff / max(estimated_ff, 1.0)
    severity = measured_ff / max(peak_ff, 1.0)
    return min(100.0, ratio * severity * severity) if severity > 1 and ratio > DETOUR_RATIO else 0.0


class Limits(GridCosts):
    """Reject moves raising the original peak load or resistance in any wire family."""

    def __init__(self, layout, regions, measured):
        super().__init__(layout)
        self.kinds = {n: group(n) for n in self.row}
        self.guard = Counter()
        self.focus = {}
        self.regions = {k: b for b in regions for k in b}
        for n, r in self.row.items():
            for key in ("cap_ff", "max_res_ohm"):
                tag = self.kinds[n], key
                self.guard[tag] = max(self.guard[tag], r[key])
        self.limits.update(
            max=max(r["cap_ff"] for r in self.row.values()),
            ohm=max(r["max_res_ohm"] for r in self.row.values()),
        )
        if measured:
            for n, m in measured.items():
                r = self.row[n]
                weight = detour_weight(m["cap_ff"], r["cap_ff"], self.guard[self.kinds[n], "cap_ff"])
                if weight:
                    self.focus[n] = weight

    def evaluate(self, proposal, weight):
        change = super().evaluate(proposal, weight)
        if change is None:
            return
        delta, changed, boxes, shifts = change
        for n, r in changed.items():
            tag = self.kinds[n]
            old = self.row[n]
            for key in ("cap_ff", "max_res_ohm"):
                if r[key] > self.guard[tag, key] + 1e-9:
                    return
            if tag in ("branch", "leaf", "data"):
                cap = max(self.guard[tag, "cap_ff"], 1.0)
                scale = (r["cap_ff"] / cap) ** 6 - (old["cap_ff"] / cap) ** 6
                delta += cap * 5 * scale
                if n in self.focus:
                    delta += self.focus[n] * (net_cost(r) - net_cost(old))
        return delta, changed, boxes, shifts

    def target(self, k):
        x, y = super().target(k)
        if self.focus:
            nets = [n for n in self.nets[k] if n in self.focus]
            if not nets:
                return x, y
            n = max(nets, key=self.focus.get)
            ox, oy, _ = self.layout.instances[k]
            pins = self.layout.graph["nets"][n]
            x0, y0 = next(self.layout.pin(p) for p in pins if p.partition(":")[0] == k)
            xx, yy = zip(*(self.layout.pin(p) for p in pins if p.partition(":")[0] != k))
            return ox + sum(xx) / len(xx) - x0, oy + sum(yy) / len(yy) - y0
        region = self.regions[k]
        return (
            0.6 * x + 0.4 * sum(self.layout.instances[q][0] for q in region) / len(region),
            0.6 * y + 0.4 * sum(self.layout.instances[q][1] for q in region) / len(region),
        )


def repair(layout, seed=37, measured=None):
    """Visit regions by peak demand, or by the worst measured detour in each."""
    candidate = deepcopy(layout)
    regions = blocks(candidate, seed)
    sites = Sites(candidate)
    costs = Limits(candidate, regions, measured)
    before = summary(layout)
    weight = (
        (2 if not measured else 0.3)
        * before["estimate"]["cost"]
        / max(1.0, sum(v**6 for v in costs.bins.values()))
    )
    moves = []
    for _ in range(2):

        def priority(k):
            if measured:
                return max((costs.focus.get(n, 0) for n in costs.nets[k]), default=0.0)
            return max((costs.bins[p] for n in costs.nets[k] for p in costs.boxes[n]), default=0.0)

        order = sorted(regions, key=lambda q: -max(map(priority, q)))
        keys = [k for region in order for k in sorted(region, key=lambda k: -priority(k))]
        if measured:
            keys = [k for k in keys if priority(k) > 0.0]
        moves.append(_sweep(candidate, sites, costs, weight, keys))
    legal(candidate, layout)
    after = summary(candidate)
    report = {"before": before, "after": after, "sweeps": moves, "regions": len(regions)}
    if measured:
        prior = Scorer(layout)
        report["focus"] = {
            n: [round(prior.row(n)["cap_ff"], 3), round(costs.row[n]["cap_ff"], 3)]
            for n in sorted(costs.focus)
        }
    return candidate, report


def control(layout, path):
    """Bind an extracted core or registered route to the same custom netlist and poses."""
    return bind_control(layout.graph, sha256(layout.tcl().encode()).hexdigest(), path)


def monitored_pins(graph):
    return {
        n: pins
        for n, pins in graph["nets"].items()
        if len(pins) > 1 and group(n) in ("leaf", "branch", "data")
    }


def pin_digest(graph):
    """Distinguish timing-group permutations at fixed placement and gate count."""
    return sha256(json.dumps(monitored_pins(graph), sort_keys=True).encode()).hexdigest()


def bind_control(planned, placement_sha256, path):
    """Check the generated core's identity independently of any surrounding HD rows."""
    path = Path(path)
    expected = monitored_pins(planned)
    identity = {
        "lower_sha256": planned["lower_sha256"],
        "source_placement_sha256": placement_sha256,
    }
    # Mixed FAST layouts bind each selected LEF and SPICE view together.
    libraries = ("library_sha256",) if planned.get("profile") == "fast" else (
        "dense_spice_sha256", "narrow_spice_sha256"
    )
    identity.update({name: planned[name] for name in libraries})
    if path.is_file():
        snapshot = json.loads(path.read_text())
        snapshot.pop("repair", None)
        if snapshot["identity"] != identity:
            raise ValueError("control snapshot differs from the planned placement")
        if "pins_sha256" in snapshot and snapshot["pins_sha256"] != pin_digest(planned):
            raise ValueError("control snapshot differs from the planned wire terminals")
    else:

        def read(name):
            return json.loads((path / name).read_bytes())

        proof, graph, audit = read("results.json"), read("graph.json"), read("audit.json")
        if (path / "execution.json").is_file():
            execute.verify(path)
        if (
            not proof["routed"]
            or proof["router_violations"]
            or audit["results_sha256"] != digest(path / "results.json")
            or any(digest(path / name) != key for name, key in proof["sha256"].items())
        ):
            raise ValueError("wire reference needs a complete unchanged route")
        prior = dict(graph)
        prior.setdefault("source_placement_sha256", digest(path / "placement.tcl"))
        if any(prior[k] != v for k, v in identity.items()) or any(
            graph["nets"].get(n) != pins for n, pins in expected.items()
        ):
            raise ValueError("wire reference differs from the planned placement or pulse graph")
        rc, _ = extract((path / "routed.spef").read_text(), graph["nets"])
        if rc != read("rc.json"):
            raise ValueError("wire loads differ from SPEF")
        measured = {n: {k: rc[n][k] for k in ("cap_ff", "max_res_ohm")} for n in sorted(expected)}
        snapshot = {
            "identity": identity,
            "measured": measured,
            "results_sha256": audit["results_sha256"],
            "spef_sha256": proof["sha256"]["routed.spef"],
        }
    measured = snapshot["measured"]
    if expected.keys() != measured.keys() or any(
        not isfinite(v[key]) or v[key] < 0 for v in measured.values() for key in ("cap_ff", "max_res_ohm")
    ):
        raise ValueError("invalid measured wire loads")
    key = sha256(json.dumps(measured, sort_keys=True, allow_nan=False).encode()).hexdigest()
    if path.is_file() and snapshot.get("loads_sha256") != key:
        raise ValueError("changed wire control loads")
    snapshot["loads_sha256"] = key
    return snapshot


def choose(layout, seed, wire_control=None):
    """Keep a placement only when the requested objective improves."""
    snapshot = control(layout, wire_control) if wire_control is not None else None
    measured = snapshot["measured"] if snapshot else None
    candidate, report = repair(layout, seed, measured)
    old, new = (report[k]["pressure"] for k in ("before", "after"))
    fields = ("peak_demand", "highest_five_percent_mean")
    if measured:
        focus = report["focus"]
        weighted = [sum(measured[n]["cap_ff"] * pair[i] for n, pair in focus.items()) for i in range(2)]
        report["weighted_load_ff2"] = weighted
        accepted = weighted[1] < weighted[0] and all(new[k] <= 1.05 * old[k] for k in fields)
    else:
        accepted = all(new[k] < old[k] for k in fields)
    report["selected"] = "candidate" if accepted else "original"
    report["placement_sha256"] = sha256(candidate.tcl().encode()).hexdigest()
    if snapshot:
        snapshot["repair"] = report
    return candidate if accepted else layout, report, snapshot
