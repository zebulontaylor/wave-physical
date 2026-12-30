"""Screen single-rail gate edits with continuous events and measured relay pulses.

Run from wave-physical with a routed dot and its three calibration bursts.

python3 -B -m surfing.single_rail.predict build/surfing/p15_split/carry5 \
    build/surfing/p15_split/p1270 --candidate candidate/design.json

The model predicts changes in setup and hold from TT timing tables. A
candidate design.json reuses the original wire capacitance. Pass a routed
candidate directory to use its extracted wires instead. The period estimate
uses the original FAST recovery time and assumes sufficient pulse height.
"""

import argparse
from bisect import bisect_right
from collections import defaultdict
from dataclasses import asdict, dataclass, replace
import json
import os
from pathlib import Path
import re
from statistics import median

from surfing.compile.emit import vectors
from surfing.compile_dot.fast_dot import CARRY, FRESH, TRAIN
from surfing.tile.trace import edges, payload_sha256, read_raw
from surfing.wires.report import digest, extract

from . import check, fit_banks, map as mapper, pulse_check
from .route import OPENROAD

BURSTS = {"training": CARRY, "fresh": FRESH, "challenge": TRAIN}
RELAY_CAP = {"E": 1.4, "FAST": 3.4, "D": 1.4}


def _index(axis, value):
    index = max(0, min(len(axis) - 2, bisect_right(axis, value) - 1))
    return index, (value - axis[index]) / (axis[index + 1] - axis[index])


def _table(block):
    """Read a SKY130 delay or transition table in ps and fF."""
    rows = [tuple(1000 * float(n) for n in row.split(",")) for row in re.findall(r'"([^"]+)"', block)]
    slew, load, *table = rows
    if len(slew) != len(table) or any(len(row) != len(load) for row in table):
        raise ValueError("wrong Liberty table dimensions")
    return slew, load, table


def _interpolate(table, slew, load):
    x, y, rows = table
    i, dx = _index(x, slew)
    j, dy = _index(y, load)
    first = rows[i][j] + dy * (rows[i][j + 1] - rows[i][j])
    second = rows[i + 1][j] + dy * (rows[i + 1][j + 1] - rows[i + 1][j])
    return first + dx * (second - first)


class Library:
    """Load just the standard-cell families used by the dot mapper."""

    def __init__(self, path):
        self.caps = {}
        self.arcs = {}
        _, *blocks = re.split(r'(?=^    cell \(")', path.read_text(), flags=re.M)
        for block in blocks:
            kind = block.split('"')[1].removeprefix(mapper.PREFIX)
            if kind not in (mapper.LOGIC | mapper.REWRITTEN_LOGIC | mapper.DELAYS |
                            mapper.sizes.BASE.keys()):
                continue
            for pin, cap in re.findall(r'pin \("(\w+)"\) \{\s+capacitance : ([\d.]+);', block):
                self.caps[kind, pin] = 1000 * float(cap)
            for timing in block.split("timing () {")[1:]:
                pin, = re.findall(r'related_pin : "(\w+)";', timing)
                sense, = re.findall(r'timing_sense : "(\w+)";', timing)
                for out, direction in enumerate(("fall", "rise")):
                    tables = []
                    for label in ("cell_" + direction, direction + "_transition"):
                        body = timing.split(label + " (")[1].split("}")[0]
                        tables.append(_table(body.split("{", 1)[1]))
                    src = out if sense == "positive_unate" else 1 - out
                    self.arcs[kind, pin, src, out] = tables

    def delay(self, kind, pin, src, out, slew, load):
        delay, transition = self.arcs[kind, pin, src, out]
        return _interpolate(delay, slew, load), _interpolate(transition, slew, load)


@dataclass(frozen=True)
class Edge:
    time: float
    bit: int
    slew: float
    path: tuple
    launch: int = 0
    source_bit: int | None = None


@dataclass
class Signal:
    initial: int
    edges: list


def _logic(kind, bits):
    family = kind.rsplit("_", 1)[0]
    if family in ("clkbuf", "clkdlybuf4s25", "dlygate4sd3"):
        return bits["A"]
    if family == "inv":
        return 1 - bits["A"]
    if family == "maj3":
        return int(sum(bits.values()) >= 2)
    if family in ("a22oi", "o22ai"):
        a, b, c, d = (bits[pin] for pin in ("A1", "A2", "B1", "B2"))
        return 1 - ((a & b) | (c & d) if family == "a22oi" else (a | b) & (c | d))
    a, b = bits["A"], bits["B"]
    return {"and2": a & b, "nand2": 1 - (a & b), "nor2": 1 - (a | b),
            "xor2": a ^ b, "xnor2": 1 - (a ^ b)}[family]


def propagate(cell, signals, library, load, scale=1):
    """Merge absolute-time events at one gate, preserving pulses across launches."""
    name, kind = cell["name"], cell["type"]
    inputs = {pin: signals[net] for pin, net in cell["pins"].items()
              if pin != mapper.output_pin(kind)}
    bits = {pin: signal.initial for pin, signal in inputs.items()}
    initial = current = _logic(kind, bits)
    changes = sorted(((pin, edge) for pin, signal in inputs.items() for edge in signal.edges),
                     key=lambda event: event[1].time)
    output = []
    for pin, edge in changes:
        bits[pin] = edge.bit
        new = _logic(kind, bits)
        if new == current:
            continue
        current = new
        if output and output[-1].time > edge.time:
            # A return to the old value before the pending half-supply
            # crossing suppresses both edges of this pulse.
            output.pop()
            continue
        delay, slew = library.delay(kind, pin, edge.bit, new, edge.slew, load)
        output.append(Edge(edge.time + scale * delay, new, scale * slew,
                           edge.path + (name + "/" + pin,), edge.launch, edge.source_bit))
    return Signal(initial, output)


def _inputs(design, words, period):
    signals = {}
    for index, net in enumerate(design["inputs"]):
        bits = [(word >> index) & 1 for word in words]
        changes = [Edge(i * period, bit, 18, (net,), i, bit) for i, bit in enumerate(bits)
                   if i and bit != bits[i - 1]]
        signals[net] = Signal(bits[0], changes)
    return signals


def _loads(design, library, wires):
    """Include every fanout pin before looking up any output delay."""
    loads = defaultdict(float, wires)
    for cell in design["cells"]:
        kind = cell["type"]
        for pin, net in cell["pins"].items():
            if pin == mapper.output_pin(kind):
                continue
            loads[net] += RELAY_CAP[pin] if kind == mapper.RELAY else library.caps[kind, pin]
    for net in design["outputs"]:
        loads[net] += 6
    return loads


def _route(variant):
    """Bind the design and wire loads to one completed route."""
    route = Path(variant) / "route"
    summary = json.loads((route / "summary.json").read_text())
    for name in ("design.json", "design.spef", "nets.json"):
        if digest(route / name) != summary["sha256"][name]:
            raise ValueError(f"stale route {name}")
    design = json.loads((route / "design.json").read_text())
    nets = json.loads((route / "nets.json").read_text())
    rc, _ = extract((route / "design.spef").read_text(), nets)
    return design, summary, {net: row["cap_ff"] for net, row in rc.items()}


def _clock(design, library, loads):
    """Measure the model's root-to-leaf delay and slew on both edges."""
    signals = {}
    for root in design["phases"] + design["evaluates"]:
        signals[root] = Signal(0, [Edge(0, 1, 24, (root,)), Edge(1000, 0, 24, (root,))])
    for cell in design["cells"]:
        if cell["type"] != mapper.RELAY and cell["pins"].get("A") in signals:
            net = cell["pins"][mapper.output_pin(cell["type"])]
            signals[net] = propagate(cell, signals, library, loads[net])
    delays = {}
    for name, signal in signals.items():
        rise, fall = signal.edges
        delays[name] = (rise.time - .65 * rise.slew, rise.time, fall.time - 1000,
                        fall.time - 1000 + .65 * fall.slew)
    return delays


def _window(signal, bit, center):
    """Bound the expected rail by the closest two modeled transitions."""
    times = [edge.time for edge in signal.edges]
    index = bisect_right(times, center)
    if (signal.edges[index - 1].bit if index else signal.initial) != bit:
        # A trial may need a new evaluation phase. Find the nearest interval
        # in which the target value is present and report its actual bounds.
        if not times:
            return None, None
        if index == len(times) or (index and center - times[index - 1] < times[index] - center):
            index -= 1
        else:
            index += 1
    left = signal.edges[index - 1] if index else None
    right = signal.edges[index] if index < len(times) else None
    return left, right


@dataclass(frozen=True)
class Limit:
    """Required time in ps including the guard. Path names come from the event model."""

    role: str
    relay: str
    word: int
    side: str
    bit: int
    bound: float
    path: tuple = ()
    anchored: bool = False
    source_word: int | None = None
    source_bit: int | None = None


def _bound(role, relay, word, bit, side, edge, offset, guard):
    setup = side == "setup"
    if edge is None:
        return None
    stamp = edge.time + (1 if setup else -1) * .65 * edge.slew
    value = (stamp - offset if setup else offset - stamp) + guard
    return Limit(role, relay, word, side, bit, value, edge.path,
                 source_word=edge.launch, source_bit=edge.source_bit)


def _observations(folder, summary, schedule, *, training_only=False):
    """Read actual D bands and X crossings for calibration."""
    def invalid_clock(*fault):
        raise ValueError(f"invalid clock pulse {fault}")

    measured, clocks, pulses, banks, words = {}, defaultdict(list), defaultdict(list), None, {}
    for role, path in BURSTS.items():
        if training_only and role != "training":
            continue
        source = folder / role
        if any("holdout" in (source / name).resolve().parts
               for name in ("meta.json", "trace.raw", "results.json")):
            raise ValueError("holdout is reserved for replay")
        meta = json.loads((source / "meta.json").read_text())
        report = json.loads((source / "results.json").read_text())
        raw = source / "trace.raw"
        words[role] = [word for word, _ in vectors(path)]
        if (meta["words"] != words[role] or meta["route_sha256"] != summary["sha256"]
                or meta["corner"] != "tt" or meta["schedule"] != schedule
                or report["verdict"] != "pass"
                or payload_sha256(raw) != report["samples_sha256"]):
            raise ValueError(f"mismatched {role} trace")
        time, volts = read_raw(raw, meta["stop_ps"])
        observed, errors = fit_banks.measure(meta, time, volts)
        if errors:
            raise ValueError(f"invalid {role} measurements {errors}")
        banks = observed if banks is None else [fit_banks._merge(a, b)
                                                for a, b in zip(banks, observed, strict=True)]
        launches, period, supply = meta["launches_ps"], meta["period_ps"], meta["supply_v"]
        for index, stage in enumerate(meta["stages"]):
            gates = pulse_check.clocks(stage, launches, period, time, volts, supply, invalid_clock)
            start = meta["stages"][index - 1]["eval_open_ps"] if index else 0
            end = meta["stages"][index - 1]["close_ps"] if index else period
            for pulse in stage["pulses"]:
                name = pulse["name"]
                es, fs = gates[pulse["e"]], gates[pulse["fast"]]
                crossing = edges(time, volts[pulse["x"]], .5 * supply)
                low = edges(time, volts[pulse["x"]], .2 * supply)
                high = edges(time, volts[pulse["x"]], .8 * supply)
                active = 0
                for i, (bit, launch, e, f) in enumerate(zip(pulse["values"], launches, es, fs, strict=True)):
                    left, right = check.settled(time, volts[pulse["d"]], bit, e[0], e[3], supply)
                    setup = left - e[0] + stage["eval_open_ps"] - start + meta["guard_ps"]
                    hold = e[3] - right + end - stage["eval_open_ps"] + meta["guard_ps"]
                    for side, value in (("setup", setup), ("hold", hold)):
                        measured[role, name, i, side] = Limit(role, name, i, side, bit, value, anchored=True)
                    for pin, times, opening, closing in (("E", e, "eval_open_ps", "eval_close_ps"),
                                                         ("FAST", f, "open_ps", "close_ps")):
                        clocks[name, pin].append(tuple(t - launch - stage[key]
                                                       for t, key in zip(times, (opening, opening, closing, closing))))
                    if bit:
                        up, down = (crossing[side][active] for side in ("rise_ps", "fall_ps"))
                        rise = high["rise_ps"][active] - low["rise_ps"][active]
                        fall = low["fall_ps"][active] - high["fall_ps"][active]
                        pulses[name].append((up - e[1], down - f[2], rise, fall))
                        active += 1
    return measured, clocks, pulses, banks, words


def _relay_model(load, pulse=None, original_load=0):
    """Use the measured X crossing when available and adjust for changed fanout."""
    # Approximate P24 first-bank slopes in ps/fF for rise, fall and the
    # respective 20–80% transition times. New relays use the zero-load fit.
    slopes = (3.6, 2.7, 7.0, 3.0)
    if pulse:
        base = [median(column) for column in zip(*pulse)]
        return tuple(t + slope * (load - original_load) for t, slope in zip(base, slopes))
    return tuple(t + slope * load for t, slope in zip((66, 84, 24, 15), slopes))


def _relay_signal(name, bits, period, tail, clock_e, clock_fast, model):
    """Emit a pulse for each asserted word, including consecutive ones."""
    rise, fall, slew_up, slew_down = model
    changes = []
    for i, bit in enumerate(bits):
        if bit:
            start = i * period + clock_e[1] + rise
            stop = i * period + tail + clock_fast[2] + fall
            if start >= stop or changes and changes[-1].time >= start:
                raise ValueError(f"invalid predicted pulse on {name}")
            changes.extend([Edge(start, 1, slew_up, (name,), i, 1), Edge(stop, 0, slew_down, (name,), i, 0)])
    return Signal(0, changes)


def _relays(design):
    return {c["name"]: c for c in design["cells"] if c["type"] == mapper.RELAY}


class Predictor:
    """Score alternative mappings against one routed and measured reference."""

    def __init__(self, variant, trial, liberty=None, *, training_only=False):
        trial = Path(trial)
        if "holdout" in (trial / "schedule.json").resolve().parts:
            raise ValueError("holdout is reserved for replay")
        self.design, summary, self.wires = _route(variant)
        self.schedule = json.loads((trial / "schedule.json").read_text())
        liberty = liberty or Path(os.environ.get("SKY130HD", OPENROAD / "test/sky130hd")) / mapper.TT
        self.liberty_hash = summary["platform_sha256"][mapper.TT]
        if digest(liberty) != self.liberty_hash:
            raise ValueError("expected the routed TT library")
        self.library = Library(liberty)
        self.relays = _relays(self.design)
        self.loads = _loads(self.design, self.library, self.wires)
        self.clock = _clock(self.design, self.library, self.loads)
        (self.measured, self.clocks, self.pulses, self.banks,
         self.words) = _observations(trial, summary, self.schedule, training_only=training_only)
        raw_limits = self.simulate(self.design)
        # The TT tables use different device models from the routed traces.
        # Normalize the data paths using setup transitions within one period.
        scale = []
        for bank in range(2):
            ratios = [self.measured[key].bound / raw.bound for key, raw in raw_limits.items()
                      if self.relays[raw.relay]["stage"] == bank and raw.side == "setup"
                      and raw.bound > 0 and self.measured[key].bound > 0]
            scale.append(median(ratios))
        self.scale = scale
        self.reference = self.simulate(self.design, scale=scale)

    def _clock_offsets(self, relays, clock):
        """Apply modeled clock changes to the measured leaf crossings."""
        offsets = {}
        for name, cell in relays.items():
            for pin in ("E", "FAST"):
                net = cell["pins"][pin]
                if name in self.relays:
                    old = self.relays[name]["pins"][pin]
                    actual = [median(column) for column in zip(*self.clocks[name, pin])]
                    offsets[name, pin] = tuple(t + new - prev for t, new, prev in
                                               zip(actual, clock[net], self.clock[old]))
                else:
                    offsets[name, pin] = clock[net]
        return offsets

    def simulate(self, design, eval_width=None, *, scale=(1, 1), wires=None, bursts=None):
        """Return the limiting event at each D pin for every launch and side."""
        schedule = self.schedule
        width = schedule["eval_width_ps"] if eval_width is None else eval_width
        period = schedule["period_ps"]
        if not 40 < width < period - 40:
            raise ValueError("invalid E width")
        tail = schedule["widths_ps"][0] - self.banks[0].lead
        phases = schedule["eval_ps"]
        starts = (0, phases[0])
        ends = (period, phases[0] + tail)
        if len(design["banks"]) != 2:
            raise ValueError("expected two pulse banks")
        if any(design[key] != self.design[key] for key in ("inputs", "outputs")):
            raise ValueError("candidate changed the operand or result ports")
        loads = _loads(design, self.library, self.wires if wires is None else wires)
        relays = _relays(design)
        clock = _clock(design, self.library, loads)
        offsets = self._clock_offsets(relays, clock)
        limits = {}
        for role, words in (self.words if bursts is None else bursts).items():
            signals = _inputs(design, words, period)
            expected = [mapper.evaluate(design, word, nets=True) for word in words]
            for word, values in zip(words, expected, strict=True):
                output = sum(values[net] << i for i, net in enumerate(design["outputs"]))
                if output != check.dot4(word):
                    raise ValueError(f"incorrect settled result for {word:#x}")
            for cell in design["cells"]:
                name, kind, pins = (cell[k] for k in ("name", "type", "pins"))
                out = pins[mapper.output_pin(kind)]
                if out in clock:
                    continue
                if kind != mapper.RELAY:
                    signals[out] = propagate(cell, signals, self.library, loads[out], scale[cell["stage"]])
                    continue
                bank = cell["stage"]
                bits = [result[out] for result in expected]
                if bank == 0:
                    prev = self.relays.get(name)
                    old_load = self.loads[prev["pins"]["X"]] if prev else 0
                    model = _relay_model(loads[out], self.pulses.get(name), old_load)
                    signals[out] = _relay_signal(name, bits, period, tail, offsets[name, "E"],
                                                 offsets[name, "FAST"], model)
                e = offsets[name, "E"]
                for i, bit in enumerate(bits):
                    opening = i * period + e[0]
                    closing = i * period + width + e[3]
                    center = phases[bank] - starts[bank] + (opening + closing) / 2
                    left, right = _window(signals[pins["D"]], bit, center)
                    for side, edge, origin in (("setup", left, opening),
                                               ("hold", right, closing + ends[bank] - starts[bank])):
                        limit = _bound(role, name, i, bit, side, edge, origin, schedule["guard_ps"])
                        if limit:
                            limits[role, name, i, side] = limit
        return limits

    def probe(self, words):
        """Estimate guard slack for new words using the same routed clock.

        Transfer the difference between the new and calibration extrema
        at each pin. A missing transition in either stream leaves that side
        unestimated. A negative slack predicts a guard miss.
        """
        modeled = self.simulate(self.design, scale=self.scale, bursts={"probe": words})
        slack = []
        for name, relay in self.relays.items():
            bank = relay["stage"]
            schedule = self.schedule
            start = schedule["eval_ps"][bank]
            previous = schedule["eval_ps"][0] if bank else 0
            end = schedule["phases_ps"][0] + schedule["widths_ps"][0] if bank else schedule["period_ps"]
            for side, available in (("setup", start - previous), ("hold", end - start)):
                def worst(limits):
                    return max((item for item in limits.values()
                                if item.relay == name and item.side == side),
                               key=lambda item: item.bound, default=None)

                new, base = worst(modeled), worst(self.reference)
                if new is None or base is None:
                    continue
                value = worst(self.measured).bound + new.bound - base.bound
                slack.append(dict(relay=name, side=side, word=new.word, path=new.path,
                                  slack_ps=round(available - value, 3)))
        return slack

    def estimate(self, design, eval_width=None, *, wires=None):
        """Transfer the observed margin when the same event still limits D.

        If a hazard appears or disappears, retain the original measured
        constraint and consider any new modeled edge in the current slot.
        """
        width = self.schedule["eval_width_ps"] if eval_width is None else eval_width
        limits = self.simulate(design, width, scale=self.scale, wires=wires)
        relays = _relays(design)
        loads = _loads(design, self.library, self.wires if wires is None else wires)
        offsets = self._clock_offsets(relays, _clock(design, self.library, loads))
        for key, measured in self.measured.items():
            name = measured.relay
            if name not in relays:
                continue
            new, old = limits.get(key), self.reference.get(key)
            if (new and old and new.bit == old.bit and new.path == old.path
                    and new.source_word == old.source_word and new.source_bit == old.source_bit):
                limits[key] = replace(new, bound=measured.bound + new.bound - old.bound, anchored=True)
                continue
            # A missing digital edge can be a partial-swing glitch at D.
            # Carry its measured time forward with the new clock aperture.
            prior = [median(column) for column in zip(*self.clocks[name, "E"])]
            e = offsets[name, "E"]
            change = prior[0] - e[0] if measured.side == "setup" else (
                e[3] - prior[3] + width - self.schedule["eval_width_ps"])
            value = measured.bound + change
            if not new or new.bound < value or new.bound > self.schedule["period_ps"] * 1.5:
                limits[key] = replace(measured, bound=value)
        return limits

    def score(self, design, eval_width=None, *, wires=None):
        """Estimate the period required by each cone using the reference recovery."""
        limits = self.estimate(design, eval_width, wires=wires)
        relays = _relays(design)
        result = []
        for bank in range(len(self.banks)):
            sides = {side: max((item for item in limits.values()
                                if relays[item.relay]["stage"] == bank and item.side == side),
                               key=lambda item: item.bound)
                     for side in ("setup", "hold")}
            total = sides["setup"].bound + sides["hold"].bound
            if bank:
                total += self.banks[bank - 1].recovery
            result.append(dict(period_ps=round(total, 3), **sides))
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variant", type=Path)
    parser.add_argument("trial", type=Path)
    parser.add_argument("--candidate", type=Path, help="candidate design.json or routed directory")
    parser.add_argument("--liberty", type=Path)
    parser.add_argument("--eval-width", type=int, help="root E width in ps")
    parser.add_argument("--training-only", action="store_true", help="fit the carry burst alone")
    parser.add_argument("--probe", type=Path, help="JSON with a words array to score on the reference")
    args = parser.parse_args()
    model = Predictor(args.variant, args.trial, args.liberty, training_only=args.training_only)
    if args.probe:
        if args.candidate or args.eval_width:
            parser.error("--probe uses the reference design and its measured schedule")
        if "holdout" in args.probe.resolve().parts:
            parser.error("holdout is reserved for replay")
        words = json.loads(args.probe.read_text())["words"]
        print(json.dumps(model.probe(words), indent=2))
        return
    design, wires = model.design, None
    if args.candidate and args.candidate.is_dir():
        design, summary, wires = _route(args.candidate)
        if summary["platform_sha256"][mapper.TT] != model.liberty_hash:
            raise ValueError("candidate used a different timing library")
    elif args.candidate:
        design = json.loads(args.candidate.read_text())
    score = model.score(design, args.eval_width, wires=wires)
    print(json.dumps(dict(scale=model.scale, banks=[
        dict(period_ps=row["period_ps"], setup=asdict(row["setup"]), hold=asdict(row["hold"]))
        for row in score]), indent=2))


if __name__ == "__main__":
    main()
