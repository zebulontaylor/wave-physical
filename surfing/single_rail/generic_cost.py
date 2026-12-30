"""Rank mapped single-rail kernels with TT path, pulse and activity estimates.

The input is a topologically ordered mapping. Data and reset times within a
bank are relative to the preceding E rise and FAST fall respectively. Both
refer to launch in the first bank. Wire loads can come from route/rc.json.
"""

from collections import Counter, defaultdict
from functools import lru_cache
from math import ceil, floor, isfinite, sqrt
import os
from pathlib import Path
import re

from . import generic_hazards, generic_schedule, map as mapper, predict, pulse_schedule, route, screen


RELAY_CAP = predict.RELAY_CAP
OUTPUT_FF = 6
VDD = 1.8


class _Library(predict.Library):
    """Use the same pin directions and timing tables as the event predictor."""

    def __init__(self, path):
        super().__init__(path)
        self.caps.update({(mapper.RELAY, pin): cap for pin, cap in RELAY_CAP.items()})
        self.area = {mapper.RELAY: screen.relay_area(screen.LEF)}
        self.power = defaultdict(list)
        self.edges = defaultdict(list)
        for kind, pin, src, out in self.arcs:
            self.edges[kind].append((pin, src, out))
        for cell in re.split(r'(?=^    cell \(")', path.read_text(), flags=re.M)[1:]:
            kind = cell.split('"')[1].removeprefix(mapper.PREFIX)
            if kind not in self.edges:
                continue
            area, = re.findall(r"^        area\s*:\s*([\d.]+);", cell, re.M)
            self.area[kind] = float(area)
            for block in cell.split("internal_power () {")[1:]:
                body = block.split("\n            }", 1)[0]
                pin = re.search(r'related_pin : "(\w+)";', body)
                if pin is None:
                    continue
                for edge, label in enumerate(("fall_power", "rise_power")):
                    table = body.split(label + " (")[1].split("}")[0]
                    self.power[kind, edge].append((pin[1], predict._table(table.split("{", 1)[1])))
        if any(not self.power[kind, edge] for kind in self.edges for edge in (0, 1)):
            raise ValueError("missing output energy tables in Liberty")


@lru_cache(maxsize=4)
def _read(path, modified_ns, size):
    return _Library(path)


def library(liberty=None):
    """Return a shared read-only view of TT tables in ps, fF, fJ and µm²."""
    path = Path(liberty or Path(os.environ.get("SKY130HD", route.OPENROAD / "test/sky130hd")) / mapper.TT)
    stat = path.stat()
    return _read(path.resolve(), stat.st_mtime_ns, stat.st_size)


def _loads(design, lib, rc, partial_rc):
    pins, loads = Counter(), defaultdict(float)
    for cell in design["cells"]:
        kind = cell["type"]
        output = mapper.output_pin(kind)
        for pin, net in cell["pins"].items():
            if pin != output:
                pins[net] += 1
                loads[net] += lib.caps[kind, pin]
    for net in design["outputs"]:
        pins[net] += 1
        loads[net] += OUTPUT_FF
    if rc is not None:
        if rc.keys() - loads.keys() or not partial_rc and loads.keys() - rc.keys():
            raise ValueError("wire inventory does not match mapping")
    # Before placement approximate one branch by two cell pitches. The
    # longest branch of a local tree grows with its cluster's linear size.
    # Metal 2 RC per µm comes from the SKY130 HD platform's sky130hd.rc.
    area = sum(lib.area[cell["type"]] for cell in design["cells"])
    pitch = sqrt(area / len(design["cells"]) / .5)
    ports = set(design["inputs"] + design["outputs"] + design["phases"] + design["evaluates"])
    delay = {}
    for net, count in pins.items():
        if rc is None or partial_rc and net not in rc:
            reach = sqrt(area / .5) / 3 if net in ports else 0
            cap = .136233 * (reach + 2 * pitch * count)
            resistance = .8929 * (reach + 2 * pitch * sqrt(count))
        else:
            wire = rc[net]
            cap = wire["cap_ff"]
            resistance = wire.get("max_res_ohm", wire.get("resistance_ohm", 0))
            if not all(isfinite(x) and x >= 0 for x in (cap, resistance)):
                raise ValueError(f"invalid RC for {net}")
        # Lump half the distributed capacitance downstream of the resistor.
        delay[net] = .000693 * resistance * (loads[net] + .5 * cap)
        loads[net] += cap
    return dict(loads), delay


def loads(design, *, liberty=None, rc=None):
    """Total capacitive load in fF, including every sink, wire and receiver."""
    return _loads(design, library(liberty), rc, False)[0]


def _limits(edges, slew):
    return (floor(min(edge[0] - .65 * slew[i] for i, edge in edges.items())),
            ceil(max(edge[1] + .65 * slew[i] for i, edge in edges.items())))


def _row(name, data, e, fast, slew, load, pins, ready, low):
    er, ef = e
    fr, ff = fast
    ed, eu = slew[pins["E"]]
    fd, fu = slew[pins["FAST"]]
    ready += max(0, eu - generic_schedule.PROBE_SLEW_PS) / 2
    low += max(0, fd - generic_schedule.PROBE_SLEW_PS) / 2
    return dict(
        name=name, **data, rise_early_ps=floor(fr), rise_late_ps=ceil(fr),
        fall_early_ps=floor(ff), fall_late_ps=ceil(ff),
        eval_early_ps=floor(er), eval_late_ps=ceil(er),
        eval_opening_ps=floor(er - .65 * eu), eval_closing_ps=ceil(ef + .65 * ed),
        eval_fall_early_ps=floor(ef), eval_fall_late_ps=ceil(ef),
        fast_opening_ps=floor(fr - .65 * fu), fast_closing_ps=ceil(ff + .65 * fd),
        x_late_ps=ceil(er + ready), reset_late_ps=ceil(ff + low),
        eval_rise_slew_ps=eu, eval_fall_slew_ps=ed, fast_rise_slew_ps=fu,
        fast_fall_slew_ps=fd, eval_load_ff=load[pins["E"]], fast_load_ff=load[pins["FAST"]],
        x_load_ff=load[pins["X"]])


def _propagate(source, edges):
    result = {}
    for net, src, dst, delay in edges:
        if src not in source[net]:
            continue
        early, late = source[net][src]
        early += delay
        late += delay
        if dst in result:
            first, last = result[dst]
            early = min(first, early)
            late = max(last, late)
        result[dst] = early, late
    return result


class _Timing:
    def __init__(self, design, liberty, rc, partial_rc=False, bounds=None):
        self.lib = lib = library(liberty)
        self.loads, wire = _loads(design, lib, rc, partial_rc)
        self.arcs, self.launches, self.clocks, self.arrivals = {}, {}, {}, {}
        self.slew = slew = {}
        self.bounds = [{"relays": []} for _ in design["banks"]]
        supplied = {}
        if bounds is not None:
            if len(bounds) != len(self.bounds):
                raise ValueError("STA bank count differs from mapping")
            for i, bank in enumerate(bounds):
                for row in bank["relays"]:
                    key = i, row["name"]
                    if key in supplied:
                        raise ValueError(f"duplicate STA bounds for {key}")
                    supplied[key] = row
        launch, reset = {}, {}
        controls = design["phases"] + design["evaluates"]
        self.pulses = pulses = {port: (wire[port], wire[port]) for port in controls}
        for port in controls:
            slew[port] = (24, 24)
        for net in design["inputs"]:
            delay = wire.get(net, 0)
            self.launches[net] = (delay, 18, delay, 18)
            slew[net] = (18, 18)
            launch[net] = reset[net] = {0: (delay, delay), 1: (delay, delay)}
            self._arrival(net, launch, reset)
        for cell in design["cells"]:
            name, kind, pins = cell["name"], cell["type"], cell["pins"]
            net = pins[mapper.output_pin(kind)]
            load = self.loads[net]
            if kind == mapper.RELAY:
                rise, fall, ready, low, sr, sf = generic_schedule.relay_timing(load)
                e, fast = pulses[pins["E"]], pulses[pins["FAST"]]
                row = _row(name, self.arrivals[pins["D"]], e, fast, slew, self.loads,
                           pins, ready + wire[net], low + wire[net])
                if bounds is not None:
                    key = cell["stage"], name
                    if key not in supplied:
                        raise ValueError(f"missing STA bounds for {name}")
                    row.update(supplied.pop(key))
                self.bounds[cell["stage"]]["relays"].append(row)
                self.clocks[name] = row["eval_opening_ps"], row["eval_closing_ps"]
                up = row["eval_late_ps"] + rise + wire[net]
                down = row["fall_late_ps"] + fall + wire[net]
                self.launches[net] = (up, sr, down, sf)
                launch[net] = {1: (up, up)}
                reset[net] = {0: (down, down)}
                slew[net] = sf, sr
            else:
                transitions, edges = [0., 0.], []
                for pin, src, out in lib.edges[kind]:
                    source = pins[pin]
                    dt, slope = lib.delay(kind, pin, src, out, slew[source][src], load)
                    dt += wire[net]
                    transitions[out] = max(transitions[out], slope)
                    self.arcs[name, pin, src, out] = dt, slope
                    edges.append((source, src, out, dt))
                slew[net] = tuple(transitions)
                if pins.get("A") in pulses:
                    up, down = pulses[pins["A"]]
                    pulses[net] = (up + self.arcs[name, "A", 1, 1][0],
                                   down + self.arcs[name, "A", 0, 0][0])
                    continue
                launch[net] = _propagate(launch, edges)
                reset[net] = _propagate(reset, edges)
            self._arrival(net, launch, reset)
        if supplied:
            raise ValueError("unexpected relays in STA bounds")
        for bank in self.bounds:
            rows = bank["relays"]
            if not rows:
                raise ValueError("empty pulse bank")
            for key in rows[0]:
                if key != "name":
                    reduce = min if key.endswith(("_early_ps", "_opening_ps", "first_ps")) else max
                    bank[key] = reduce(r[key] for r in rows)

    def _arrival(self, net, launch, reset):
        sf, sr = self.slew[net]
        first, last = _limits(launch[net], (sf, sr))
        early, late = _limits(reset[net], (sf, sr))
        self.arrivals[net] = dict(first_ps=first, settled_ps=last, reset_first_ps=early,
                                  reset_settled_ps=late, rise_slew_ps=sr, fall_slew_ps=sf)


def measure(design, *, liberty=None, rc=None):
    """Compute arrivals, loads and pulse bounds together for edit selection."""
    return _Timing(design, liberty, rc)


def arrivals(design, *, liberty=None, rc=None):
    """Return data windows and worst 20–80% slews in ps by net."""
    return measure(design, liberty=liberty, rc=rc).arrivals


def timing(design, *, liberty=None, rc=None):
    """Return per-relay data and pulse bounds for generic_schedule.choose."""
    return measure(design, liberty=liberty, rc=rc).bounds


def _internal_power(model, cell, load, rises, falls):
    """Average the Liberty output energy over the possible triggering pins."""
    energy = 0.
    for edge, count in enumerate((falls, rises)):
        if not count:
            continue
        tables = model.lib.power[cell["type"], edge]
        total = 0.
        for pin, table in tables:
            slew = max(model.slew[cell["pins"][pin]])
            total += predict._interpolate(table, slew, load)
        energy += count * total / len(tables)
    return max(0., energy)


def _energy(design, model, activity, plan):
    """Estimate on-chip fJ per launch. Input drivers and pulse sources are external."""
    energy = dict(data=0., tree=0., relay=0.)
    for cell in design["cells"]:
        i, name, kind = cell["stage"], cell["name"], cell["type"]
        net = cell["pins"][mapper.output_pin(kind)]
        load = model.loads[net]
        if net in model.pulses:
            rises = falls = 1
            part = "tree"
        else:
            sample = activity[i]
            rises = sample["rises"][name] / sample["probes"]
            falls = sample["falls"][name] / sample["probes"]
            part = "data"
        if kind == mapper.RELAY:
            part = "relay"
            # The extracted g and X nodes have about 1.7 fF of incident
            # capacitance. Estimate inverter gate load from the probe's D
            # capacitance and the channel widths in pulse_relay.spice.
            # The isolated probe's 95 mV zero and 3.45 ps/fF fall-slew
            # slope imply about 38 µA (R = slope / ln 4).
            intrinsic = 1.7 + 1.07 * (.65 + .9) / .65
            wait = plan["eval_ps"][i] - plan["phases_ps"][i]
            duration = (1 - rises) * plan["widths_ps"][i] + rises * wait
            internal = intrinsic * VDD**2 * rises + .038 * VDD * duration
        else:
            internal = _internal_power(model, cell, load, rises, falls)
        energy[part] += load * VDD**2 * rises + internal
    return {part: round(fj, 4) for part, fj in energy.items()}


def _sample_period(activity, plan):
    """Apply the same root pulse, reset and read requirements to sampled data."""
    width, guard = plan["eval_width_ps"], plan["guard_ps"]
    period = width + 41
    for i, (sample, stage) in enumerate(zip(activity, plan["stages"], strict=True)):
        hold = sample["hold_ps"] + width + guard
        setup = sample["setup_ps"] + guard
        period = max(period, stage["min_tail_ps"] + stage["recovery_ps"],
                     width + max(r["eval_closing_ps"] - r["eval_opening_ps"]
                                 for r in stage["relays"]) + guard)
        if not i:
            launch_cost = hold
            period = max(period, max(setup, stage["advance_ps"]) + hold)
        else:
            recovery = plan["stages"][i - 1]["recovery_ps"]
            launch_cost += recovery + hold
            period = max(period, setup + hold + recovery, sample["clear_ps"] + guard + hold,
                         (launch_cost + stage["advance_ps"]) / (i + 1))
    return ceil(period)


def _penalty(bounds):
    # Keep a repairable tree in the search until the pulse regrouping pass.
    # These surrogate widths are only for ranking rejected trees.
    deficit = max(max(r["eval_late_ps"] - r["eval_fall_early_ps"],
                      r["rise_late_ps"] - r["fall_early_ps"]) for b in bounds for r in b["relays"])
    span = max(max(b["settled_ps"], b["reset_settled_ps"], b["x_late_ps"],
                   b["reset_late_ps"]) for b in bounds)
    penalty = 2 * max(1, span + max(0, deficit))
    return dict(period_ps=penalty, phases_ps=[0] * len(bounds), eval_ps=[0] * len(bounds),
                widths_ps=[penalty] * len(bounds))


def estimate(design, *, liberty=None, rc=None, partial_rc=False, bounds=None, words=None):
    """Score a candidate for search. A score is not a validated operating point.

    Set partial_rc=True only to reuse selected unchanged wire loads from a
    related layout. Pass paired OpenSTA bounds from the matching layout to
    replace the path estimates. A tree that fails pulse checks remains
    available for repair with feasible=False and a finite ranking penalty.
    """
    model = _Timing(design, liberty, rc, partial_rc, bounds)
    activity = generic_hazards.estimate(design, arcs=model.arcs, launches=model.launches,
                                        clocks=model.clocks, words=words)
    try:
        plan = generic_schedule.choose(model.bounds)
    except pulse_schedule.Infeasible as error:
        plan = _penalty(model.bounds)
        score = dict(feasible=False, rejection=str(error), period_ps=plan["period_ps"])
    else:
        # Rank midway between a path envelope that includes unsensitizable
        # paths and a finite sample that can miss the worst transition.
        static = plan["min_period_ps"]
        sampled = _sample_period(activity, plan)
        score = dict(feasible=True, period_ps=ceil((static + sampled) / 2),
                     static_period_ps=static, sampled_period_ps=sampled,
                     eval_width_ps=plan["eval_width_ps"])
        for key in ("min_eval_peak_ratio", "min_eval_high_90_ps", "min_fast_high_90_ps"):
            if key in plan:
                score[key] = plan[key]
    energy = _energy(design, model, activity, plan)
    area = sum(model.lib.area[c["type"]] for c in design["cells"])
    wires = "estimated" if rc is None else "partial" if partial_rc else "routed"
    samples = [{key: round(value, 3) for key, value in row.items() if key not in ("rises", "falls")}
               for row in activity]
    score.update(area_um2=round(area, 6), energy_pj=round(sum(energy.values()) / 1000, 6),
                 energy_fj=energy, activity=samples, wires=wires, opensta=bounds is not None)
    return score
