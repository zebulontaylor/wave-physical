"""Move cells on legal rows to reduce the worst relative relay arrivals.

Pass a JSON plan to route.py with --wave-place. Set mapped_sha256 to the
digest of mapped.v. Optional bounds takes the paired relay rows from
pulse_schedule.estimate or the stages from pulse_schedule.choose. Use
relay_weights to prioritize named relays, strength to scale the timing cost
relative to total wire load, and seed to vary the order of cell moves.
eval_width_ps overrides the schedule width. Raw bounds default to 200 ps.

The search estimates delay changes from wire load. Only extraction and a
fresh timing run measure the new delays.
"""

from collections import Counter, defaultdict
from functools import lru_cache
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
from random import Random


def prepare(folder, design):
    """Bind the plan to this mapping and check the paired relay inventory."""
    plan = json.loads((folder / "wave_place.json").read_text())
    if plan.keys() - {"mapped_sha256", "strength", "seed", "relay_weights", "bounds",
                      "eval_width_ps"}:
        raise ValueError("Unknown placement option")
    mapped = sha256((folder / "mapped.v").read_bytes()).hexdigest()
    if mapped != design["sha256"]["mapped.v"] or mapped != plan["mapped_sha256"]:
        raise ValueError("Placement plan and design must match mapped.v")
    relays = {c["name"]: c["stage"] for c in design["cells"] if c["type"] == "pulse_relay"}
    if not relays or not design.get("evaluates"):
        raise ValueError("Wave placement requires pulsed relays")
    weights = plan.get("relay_weights", {})
    if weights.keys() - relays.keys():
        raise ValueError("Unknown relay in placement weights")
    if any(type(v) not in (int, float) or not isfinite(v) or v <= 0
           for v in [plan.get("strength", 1), *weights.values()]):
        raise ValueError("Expected positive finite placement weights")
    if type(plan.get("seed", 0)) is not int:
        raise ValueError("Expected integer placement seed")
    width = plan.get("eval_width_ps", 200)
    if type(width) is not int or width <= 40:
        raise ValueError("Expected an E pulse wider than the 40 ps source ramp")
    if "bounds" in plan:
        stages = plan["bounds"]
        rows = [(r["name"], i) for i, stage in enumerate(stages) for r in stage["relays"]]
        if (len(stages) != len(design["phases"]) or len(rows) != len(relays)
                or dict(rows) != relays):
            raise ValueError("Expected one timing row per relay in its own bank")
        for i, stage in enumerate(stages):
            for row in stage["relays"]:
                if not all(isfinite(value) for value in offsets(row, i, stage, plan).values()):
                    raise ValueError("Expected finite arrival bounds")
    return plan


def offsets(row, stage, bank, plan):
    """Relative times that consume setup, hold and local pulse headroom."""
    early = row["reset_first_ps"] if stage else row["first_ps"]
    width = plan.get("eval_width_ps", bank.get("min_eval_ps", 180) + 20)
    result = dict(setup=row["settled_ps"] - row["eval_opening_ps"],
                  hold=row["eval_closing_ps"] - early,
                  lead=row["rise_late_ps"] - row["eval_early_ps"],
                  tail=max(bank["x_late_ps"] + 1, width + row["eval_closing_ps"])
                  - row["fall_early_ps"],
                  recovery=bank["reset_late_ps"] - row["fast_opening_ps"])
    if stage:
        result["clear"] = row["reset_settled_ps"] - row["eval_opening_ps"]
    return result


class Layout:
    """Pin centers travel with the cell. Ports and physical cells stay fixed."""

    def __init__(self, path, design):
        self.rows = {}
        self.positions = {}
        self.widths = {}
        self.pins = defaultdict(list)
        self.nets = defaultdict(set)
        self.drivers = {}
        self.branches = defaultdict(set)
        cells = {c["name"]: c for c in design["cells"]}
        for line in path.read_text().splitlines():
            kind, *fields = line.split()
            if kind == "dbu":
                self.dbu = int(fields[0])
            elif kind == "row":
                y, left, right, site, orient = fields
                self.rows[int(y)] = (int(left), int(right), int(site), orient)
            elif kind == "cell":
                name, x, y, width, logic = fields
                self.positions[name] = (int(x), int(y))
                self.widths[name] = int(width)
                if int(logic) != (name in cells):
                    raise ValueError(f"Invalid cell {name}")
            elif kind == "pin":
                name, pin, direction, x, y = fields
                net = cells[name]["pins"][pin]
                left, bottom = self.positions[name]
                self.pins[net].append((name, int(x) - left, int(y) - bottom))
                self.nets[name].add(net)
                if direction == "OUTPUT":
                    self.drivers[net] = cells[name]
                elif pin in ("E", "FAST"):
                    self.branches[net].add(name)
            elif kind == "port":
                net, direction, x, y = fields
                self.pins[net].append((None, int(x), int(y)))
                if direction == "INPUT":
                    self.drivers[net] = None
        if self.nets.keys() != cells.keys() or self.drivers.keys() != self.pins.keys():
            raise ValueError("Incomplete placement geometry")

    def load_ff(self, net, sink=None):
        driver = self.drivers[net]
        source = driver["name"] if driver is not None else None
        xs, ys = [], []
        for name, dx, dy in self.pins[net]:
            if sink is not None and name not in (sink, source):
                continue
            x, y = self.positions[name] if name else (0, 0)
            xs.append(x + dx)
            ys.append(y + dy)
        # Met3 horizontal and met2 vertical capacitance from sky130hd.rc.
        return (.214962 * (max(xs) - min(xs)) + .136233 * (max(ys) - min(ys))) / self.dbu

    def candidates(self, name):
        """Try nearby gaps on rows with the same rail orientation."""
        x, y = self.positions[name]
        width = self.widths[name]
        for row, (left, right, site, orient) in self.rows.items():
            if orient != self.rows[y][3] or abs(row - y) > 6 * self.dbu:
                continue
            occupied = sorted((a, a + self.widths[n]) for n, (a, b) in self.positions.items()
                              if b == row and n != name)
            # One site of padding on each side of each cell.
            start = left + site
            for a, b in [*occupied, (right + site, right + site)]:
                end = a - 2 * site - width
                if end >= start:
                    for target in sorted({start, end, min(end, max(start, x))}):
                        if abs(target - x) <= 8 * self.dbu and (target, row) != (x, y):
                            yield target, row
                start = b + 2 * site


def paths(layout, design, bounds):
    """Estimate the load sensitivity of each relay check, including X launches.

    Share a gate's sensitivity across its near-critical inputs. Each additional
    level doubles the weight for late data and halves it for early data.
    """
    @lru_cache(None)
    def path(net, late, reset):
        driver = layout.drivers[net]
        if driver is None:
            return 0, Counter({net: .5})
        pins = driver["pins"]
        if driver["type"] == "pulse_relay":
            # A rising X follows E. A resetting X follows FAST.
            upstream = clock(driver, "FAST" if reset else "E")
            return 0, upstream + Counter({net: 3})
        inputs = [path(n, late, reset) for n in pins.values() if n != net]
        depth = (max if late else min)(d for d, _ in inputs)
        weights = [2 ** -abs(d - depth) for d, _ in inputs]
        total = sum(weights)
        result = Counter({net: 2.5 if driver["type"].startswith("clkbuf") else 5})
        for weight, (_, source) in zip(weights, inputs, strict=True):
            for wire, coeff in source.items():
                result[wire] += weight * coeff / total
        return depth + 1, result

    def clock(cell, pin):
        net = cell["pins"][pin]
        _, terms = path(net, True, False)
        # The common tree load shifts all leaves. The last leg also changes
        # the local arrival when just one of those relays moves.
        return terms + Counter({(net, cell["name"]): .3})

    relays = {c["name"]: c for c in design["cells"] if c["type"] == "pulse_relay"}
    latest = {}
    if bounds:
        for i, bank in enumerate(bounds):
            reset = max(bank["relays"], key=lambda row: row["reset_late_ps"])
            latest[i] = clock(relays[reset["name"]], "FAST")
    else:
        for cell in relays.values():
            stage = cell["stage"]
            terms = clock(cell, "FAST")
            timing = sum(coeff * layout.load_ff(*net if isinstance(net, tuple) else (net,))
                         for net, coeff in terms.items())
            if stage not in latest or timing > latest[stage][0]:
                latest[stage] = timing, terms
        latest = {stage: terms for stage, (_, terms) in latest.items()}
    for cell in relays.values():
        stage, name, pins = cell["stage"], cell["name"], cell["pins"]
        enable, phase = clock(cell, "E"), clock(cell, "FAST")
        _, late = path(pins["D"], True, False)
        _, early = path(pins["D"], False, stage > 0)
        checks = dict(setup=(late, enable), hold=(enable, early),
                      lead=(phase, enable), tail=(enable, phase),
                      recovery=(latest[stage], phase))
        if stage:
            _, reset = path(pins["D"], True, True)
            checks["clear"] = (reset, enable)
        for check, (positive, negative) in checks.items():
            terms = positive.copy()
            terms.subtract(negative)
            yield stage, name, check, {k: v for k, v in terms.items() if v}


class Objective:
    """Penalize the upper end of each bank's relative timing distribution."""

    def __init__(self, layout, design, plan):
        self.wires = {net: layout.load_ff(net) for net in layout.pins}
        self.branches = {(net, sink): layout.load_ff(net, sink)
                         for net, sinks in layout.branches.items() for sink in sinks}
        loads = {**self.wires, **self.branches}
        self.terms = defaultdict(list)
        self.values = {}
        self.weights = {}
        self.targets = {}
        measured = {r["name"]: offsets(r, i, bank, plan)
                    for i, bank in enumerate(plan.get("bounds", []))
                    for r in bank["relays"]}
        self.input_loads = {n: self.wires[n] for n in design["inputs"]}
        for stage, name, check, coeffs in paths(layout, design, plan.get("bounds")):
            key = (stage, name, check)
            estimate = sum(loads[n] * c for n, c in coeffs.items())
            value = measured[name][check] if measured else estimate
            self.values[key] = value
            self.weights[key] = plan.get("strength", 1) * plan.get("relay_weights", {}).get(name, 1)
            group = stage, check
            # Keep pressure on paths within 40 ps of each original limiting check.
            self.targets[group] = max(self.targets.get(group, -float("inf")), value - 40)
            for net, coeff in coeffs.items():
                self.terms[net].append((key, coeff))

    def penalty(self, key, value):
        stage, _, check = key
        return self.weights[key] * max(0, value - self.targets[stage, check]) ** 2

    def change(self, layout, nets, commit=False):
        """Update only terms touched by moved pins, once per shared wire."""
        shifts = defaultdict(float)
        delta = 0
        for net in sorted(nets):
            load = layout.load_ff(net)
            # The input drivers are outside this layout. Avoid lengthening their
            # branches to compensate for late internal data.
            if not commit and net in self.input_loads and load > self.input_loads[net]:
                return float("inf")
            change = load - self.wires[net]
            # Charge all wires, including those outside the selected paths.
            delta += 20 * change
            for key, coeff in self.terms[net]:
                shifts[key] += coeff * change
            if commit:
                self.wires[net] = load
            for sink in sorted(layout.branches[net]):
                branch = (net, sink)
                load = layout.load_ff(net, sink)
                change = load - self.branches[branch]
                for key, coeff in self.terms[branch]:
                    shifts[key] += coeff * change
                if commit:
                    self.branches[branch] = load
        for key, change in shifts.items():
            old = self.values[key]
            delta += self.penalty(key, old + change) - self.penalty(key, old)
            if commit:
                self.values[key] = old + change
        return delta

    def report(self):
        groups = defaultdict(list)
        for (stage, _, check), value in self.values.items():
            groups[stage, check].append(value)
        worst = {f"{stage}/{check}": round(max(values), 4)
                 for (stage, check), values in groups.items()}
        spread = {f"{stage}/{check}": round(max(values) - min(values), 4)
                  for (stage, check), values in groups.items()}
        score = sum(self.penalty(k, v) for k, v in self.values.items())
        return dict(score=round(score + 20 * sum(self.wires.values()), 4),
                    wire_ff=round(sum(self.wires.values()), 4),
                    worst_ps=worst, spread_ps=spread)


def optimize(layout, design, plan):
    objective = Objective(layout, design, plan)
    rng = Random(plan.get("seed", 0))
    cells = sorted(layout.nets)
    for _ in range(4):
        rng.shuffle(cells)
        for name in cells:
            best = layout.positions[name]
            best_delta = -1e-6
            for candidate in list(layout.candidates(name)):
                layout.positions[name] = candidate
                delta = objective.change(layout, layout.nets[name])
                if delta < best_delta:
                    best, best_delta = candidate, delta
            layout.positions[name] = best
            objective.change(layout, layout.nets[name], commit=True)


def audit(folder):
    """Check the final coordinates against the requested moves and routed cells."""
    design = json.loads((folder / "design.json").read_text())
    plan = prepare(folder, design)
    before = Layout(folder / "wave_before.tsv", design)
    after = Layout(folder / "wave_after.tsv", design)
    expected = before.positions.copy()
    for line in (folder / "wave_moves.tsv").read_text().splitlines():
        name, x, y = line.split()
        expected[name] = (int(x), int(y))
    if after.positions != expected:
        raise ValueError("Unexpected change to wave placement")
    placed = json.loads((folder / "placement.json").read_text())
    for name, cell in placed.items():
        if after.positions[name] != tuple(round(cell[k] * after.dbu) for k in ("x_um", "y_um")):
            raise ValueError(f"Routing changed placement of {name}")
    obj = Objective(before, design, plan)
    initial = obj.report()
    obj.change(after, after.pins, commit=True)
    final = obj.report()
    if final["score"] > initial["score"]:
        raise ValueError("Wave placement increased the estimated cost")
    report = dict(before=initial, after=final, paired="bounds" in plan,
                  moved=sum(before.positions[n] != after.positions[n] for n in before.nets))
    (folder / "wave_place_report.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


if __name__ == "__main__":
    folder = Path(".")
    design = json.loads((folder / "design.json").read_text())
    plan = prepare(folder, design)
    layout = Layout(folder / "wave_before.tsv", design)
    original = layout.positions.copy()
    optimize(layout, design, plan)
    moves = [f"{name} {x} {y}\n" for name, (x, y) in layout.positions.items()
             if original[name] != (x, y)]
    (folder / "wave_moves.tsv").write_text("".join(moves))
    print(f"Wave placement moved {len(moves)} cells")
