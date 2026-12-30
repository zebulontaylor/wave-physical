"""Estimate single-rail wire loads for OpenSTA from mapped connectivity.

The default uses only design.json and the calibration routes below. A prior
placement can refine estimates for unchanged or resized instances. The
SPEF models wire capacitance as grounded load and uses one resistor per sink.
The calibration covers one dot at about 48% utilization. Shared tile inputs
and pulse roots can span much longer wires than this model predicts.

Run python3 -B -m surfing.single_rail.wire_estimate from wave-physical to
compare ideal, estimated and extracted timing on the held-out mappings.
"""

import argparse
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
import json
from math import isfinite, sqrt
import os
from pathlib import Path
from statistics import fmean
import subprocess
import tarfile
from tempfile import TemporaryDirectory

from . import map as mapper, pulse_schedule, route, sizes
from ..wires.report import digest


EVIDENCE = Path(__file__).with_name("evidence")
TRAINING = (
    "balanced2", "compact2", "compact5", "cut2", "cut3", "feedback2", "lean2",
    "majority2", "padded3", "route", "staggeredCarry", "threeBank", "trim14",
)
# Each validation design has a separate reference placement. Neither the
# target placement nor the extracted RC is an input to its predictions.
HOLDOUT = {
    "carry5": "cut2", "compact3": "threeBank", "cut3direct": "cut3",
    "join3": "cut3", "retime5": "compact5",
}


@dataclass
class Net:
    driver: str
    sinks: list[str]
    kind: str


def _nets(design):
    """Use the mapped pin directions even when the clock and data buffers match."""
    controls = design["phases"] + design["evaluates"]
    inputs = design["inputs"] + controls
    ports = inputs + design["outputs"]
    cells = {cell["name"]: cell for cell in design["cells"]}
    if len(cells) != len(design["cells"]) or len(set(ports)) != len(ports):
        raise ValueError("duplicate instance or port")
    drivers = {port: port for port in inputs}
    sinks = defaultdict(list)
    for port in design["outputs"]:
        sinks[port].append(port)
    for name, cell in cells.items():
        output = mapper.output_pin(cell["type"])
        net = cell["pins"][output]
        if net in drivers:
            raise ValueError(f"multiple drivers on {net}")
        drivers[net] = f"{name}:{output}"
        for pin, wire in cell["pins"].items():
            if pin != output:
                sinks[wire].append(f"{name}:{pin}")
    if drivers.keys() != sinks.keys():
        raise ValueError(f"missing driver or load on {sorted(drivers.keys() ^ sinks.keys())}")

    clocks = set(controls)
    pending = list(controls)
    while pending:
        for pin in sinks[pending.pop()]:
            cell = cells[pin.split(":")[0]]
            if cell["type"] == mapper.BUFFER and cell["pins"]["X"] not in clocks:
                clocks.add(cell["pins"]["X"])
                pending.append(cell["pins"]["X"])

    def kind(net, driver, loads):
        if net in controls:
            return "pulse_port"
        if net in inputs:
            return "input"
        if net in design["outputs"]:
            return "output"
        source = cells[driver.split(":")[0]]
        targets = [cells[p.split(":")[0]] for p in loads]
        if any(p.endswith((":E", ":FAST")) for p in loads):
            return "output_leaf" if source["stage"] == len(design["phases"]) - 1 else "leaf"
        if net in clocks:
            return "pulse_branch"
        if source["type"] == mapper.RELAY:
            return "relay"
        if source["type"] in mapper.DELAYS:
            return "delay"
        if all(c["type"] in mapper.DELAYS for c in targets):
            return "pad"
        if all(c["type"] == mapper.RELAY for c in targets):
            return "boundary"
        return "logic"

    return {name: Net(driver, sorted(sinks[name]), kind(name, driver, sinks[name]))
            for name, driver in sorted(drivers.items())}


def _centers(design, placement, reference_path=None):
    """Keep an old center after resizing only when every pin still matches."""
    positions = {}
    reference = None
    for cell in design["cells"]:
        name, master = cell["name"], cell["type"]
        box = placement.get(name)
        if not box:
            continue
        old = box.get("master", "").removeprefix(mapper.PREFIX)
        if old != master:
            if reference_path is None or sizes.BASE.get(old, old) != sizes.BASE.get(master, master):
                continue
            # A placement box alone cannot establish the old connectivity.
            # Look up the routed mapping only for a possible drive change.
            if reference is None:
                source = json.loads(reference_path.read_text())
                reference = {c["name"]: c for c in source["cells"]}
            prior = reference.get(name)
            if not prior or prior.get("type") != old or prior.get("pins") != cell["pins"]:
                continue
        x, y, w, h = (box[k] for k in ("x_um", "y_um", "width_um", "height_um"))
        if not all(map(isfinite, (x, y, w, h))) or min(w, h) <= 0:
            raise ValueError(f"invalid placement for {name}")
        positions[name] = (x + w / 2, y + h / 2)
    return positions


def _span(net, positions):
    """Half-perimeter in µm, excluding ports whose coordinates are unavailable."""
    names = [p.split(":")[0] for p in [net.driver, *net.sinks] if ":" in p]
    if len(names) < 2 or any(name not in positions for name in names):
        return None
    x, y = zip(*(positions[name] for name in names))
    return max(x) - min(x) + max(y) - min(y)


def _read(archive, summary, filename):
    data = archive.extractfile(f"route/{filename}").read()
    if sha256(data).hexdigest() != summary["sha256"][filename]:
        raise ValueError(f"{archive.name}: changed {filename}")
    return data


@dataclass(frozen=True)
class Model:
    fanout: float
    cap_ff: float
    resistance_ohm: float
    span_um: float
    cap_per_um: float
    resistance_per_um: float

    @classmethod
    def fit(cls, rows):
        """Fit wire C and longest source-to-load R against cell-center span."""
        fanout, caps, resistances, spans = zip(*rows)
        mean_span = fmean(spans)
        offsets = [value - mean_span for value in spans]
        spread = sum(value**2 for value in offsets)

        def slope(values):
            if not spread:
                return 0.
            return sum(dx * value for dx, value in zip(offsets, values)) / spread

        return cls(fmean(fanout), fmean(caps), fmean(resistances), mean_span,
                   slope(caps), slope(resistances))

    def estimate(self, fanout, span):
        if span is None:
            # For a sparse fanout group, scale the class mean by the number
            # of branches. Only the longest branch contributes to peak R.
            ratio = fanout / self.fanout
            cap = self.cap_ff * ratio
            resistance = self.resistance_ohm * sqrt(ratio)
        else:
            offset = span - self.span_um
            cap = self.cap_ff + self.cap_per_um * offset
            resistance = self.resistance_ohm + self.resistance_per_um * offset
        return dict(cap_ff=max(0.1, cap), resistance_ohm=max(1., resistance))


@lru_cache(maxsize=1)
def _models():
    """Fit once per process from the audited, coupled route totals."""
    classes, groups = defaultdict(list), defaultdict(list)
    for name in TRAINING:
        with tarfile.open(EVIDENCE / f"{name}.tar.xz") as archive:
            summary = json.load(archive.extractfile("route/summary.json"))
            design = json.loads(_read(archive, summary, "design.json"))
            nets = _nets(design)
            positions = _centers(design, json.loads(_read(archive, summary, "placement.json")))
            rc = json.loads(_read(archive, summary, "rc.json"))
        if rc.keys() != nets.keys() or len(positions) != len(design["cells"]):
            raise ValueError(f"{name}: incomplete calibration data")
        for wire, net in nets.items():
            fanout = len(net.sinks)
            span = _span(net, positions)
            row = (fanout, rc[wire]["cap_ff"], rc[wire]["max_res_ohm"], span or 0.)
            classes[net.kind].append(row)
            groups[net.kind, fanout].append(row)

    # Rare fanouts borrow their class's slope instead of fitting one route.
    models = {kind: Model.fit(rows) for kind, rows in classes.items()}
    models.update({key: Model.fit(rows) for key, rows in groups.items() if len(rows) >= 8})
    return models


def _estimate(design, placement):
    nets = _nets(design)
    reference = None
    if isinstance(placement, (str, Path)):
        path = Path(placement)
        placement = json.loads(path.read_text())
        if path.with_name("design.json").is_file():
            reference = path.with_name("design.json")
    positions = _centers(design, placement, reference) if placement is not None else {}
    models = _models()
    rc = {}
    for name, net in nets.items():
        fanout = len(net.sinks)
        model = models.get((net.kind, fanout), models[net.kind])
        rc[name] = model.estimate(fanout, _span(net, positions))
    return nets, rc


def estimate_rc(design_path: Path, *, placement=None):
    """Return wire-only cap_ff and resistance_ohm by net.

    Pass a placement.json path or dictionary to use the matching cell
    centers. For a drive change, pass the routed placement path with its
    sibling design.json so the previous pin map can be checked. Nets with
    missing centers use the fanout model.
    """
    design = json.loads(Path(design_path).read_text())
    return _estimate(design, placement)[1]


def write_spef(design_path: Path, dest: Path, *, placement=None) -> Path:
    """Write a deterministic SPEF for pulse_schedule.estimate and return its path."""
    design = json.loads(Path(design_path).read_text())
    nets, rc = _estimate(design, placement)
    lines = [
        '*SPEF "ieee 1481-1999"', '*DESIGN "dot4_sr"', '*DATE ""',
        '*VENDOR "WavePipe"', '*PROGRAM "wire_estimate"', '*VERSION "1"',
        '*DESIGN_FLOW "NAME_SCOPE LOCAL" "PIN_CAP NONE"', '*DIVIDER /',
        '*DELIMITER :', '*BUS_DELIMITER []', '*T_UNIT 1 NS', '*C_UNIT 1 PF',
        '*R_UNIT 1 OHM', '*L_UNIT 1 HENRY', '*PORTS',
    ]
    for port in design["inputs"] + design["phases"] + design["evaluates"]:
        lines.append(f"{port} I")
    for port in design["outputs"]:
        lines.append(f"{port} O")
    for name, net in nets.items():
        cap_pf = rc[name]["cap_ff"] / 1000
        resistance = rc[name]["resistance_ohm"]
        lines.extend([f"*D_NET {name} {cap_pf:.12g}", "*CONN"])
        lines.append(f"*I {net.driver} O" if ":" in net.driver else f"*P {net.driver} I")
        for sink in net.sinks:
            lines.append(f"*I {sink} I" if ":" in sink else f"*P {sink} O")
        # Split the wire load between the driver and the branch endpoints.
        # Liberty supplies pin loads separately.
        lines.extend(["*CAP", f"1 {net.driver} {cap_pf / 2:.12g}"])
        for index, sink in enumerate(net.sinks, 2):
            lines.append(f"{index} {sink} {cap_pf / (2 * len(net.sinks)):.12g}")
        lines.append("*RES")
        for index, sink in enumerate(net.sinks, 1):
            lines.append(f"{index} {net.driver} {sink} {resistance:.12g}")
        lines.append("*END")
    dest = Path(dest)
    dest.write_text("\n".join(lines) + "\n")
    return dest


def _errors(values):
    return dict(samples=len(values), bias=round(fmean(values), 3),
                mae=round(fmean(map(abs, values)), 3), max_abs=round(max(map(abs, values)), 3))


def validate(liberty):
    """Compare STA predictions against separate routes with the same relay proxy."""
    if set(TRAINING) & HOLDOUT.keys() or not set(HOLDOUT.values()) <= set(TRAINING):
        raise ValueError("overlapping training and validation routes")
    caps = (1.4, 1.4, 3.4)
    settings = dict(advance_ps=110, eval_width_ps=250, guard_ps=30)
    lib_hash = digest(liberty)
    errors = {method: defaultdict(list) for method in ("ideal", "fanout", "reference")}
    periods = {}
    for name, reference in HOLDOUT.items():
        with tarfile.open(EVIDENCE / f"{reference}.tar.xz") as archive:
            summary = json.load(archive.extractfile("route/summary.json"))
            placement = json.loads(_read(archive, summary, "placement.json"))
        with TemporaryDirectory() as tmp, tarfile.open(EVIDENCE / f"{name}.tar.xz") as archive:
            summary = json.load(archive.extractfile("route/summary.json"))
            if lib_hash != summary["platform_sha256"][mapper.TT]:
                raise ValueError(f"{name}: different TT library")
            design = Path(tmp) / "design.json"
            for filename in ("design.json", "mapped.v"):
                (Path(tmp) / filename).write_bytes(_read(archive, summary, filename))

            def timing(spef):
                bounds = pulse_schedule.estimate(design, liberty, spef, cap_ff=caps)
                period = pulse_schedule.choose(bounds, **settings)["min_period_ps"]
                rows = {r["name"]: r for bank in bounds for r in bank["relays"]}
                return period, rows

            predictions = {"ideal": timing(None)}
            estimated = {}
            for method, boxes in (("fanout", None), ("reference", placement)):
                spef = write_spef(design, Path(tmp) / f"{method}.spef", placement=boxes)
                predictions[method] = timing(spef)
                estimated[method] = estimate_rc(design, placement=boxes)
            # Read the held-out extraction only after all three predictions.
            routed = Path(tmp) / "routed.spef"
            routed.write_bytes(_read(archive, summary, "design.spef"))
            actual, relays = timing(routed)
            rc = json.loads(_read(archive, summary, "rc.json"))
            periods[name] = dict(extracted=actual)
            for method, (period, rows) in predictions.items():
                if rows.keys() != relays.keys():
                    raise ValueError(f"{name}: relay inventory changed")
                periods[name][method] = period
                errors[method]["period_ps"].append(period - actual)
                if method != "ideal" and estimated[method].keys() != rc.keys():
                    raise ValueError(f"{name}: net inventory changed")
                for wire, values in rc.items():
                    guess = estimated[method][wire] if method != "ideal" else dict(
                        cap_ff=0, resistance_ohm=0)
                    errors[method]["cap_ff"].append(guess["cap_ff"] - values["cap_ff"])
                    errors[method]["max_res_ohm"].append(
                        guess["resistance_ohm"] - values["max_res_ohm"])
                for relay, row in rows.items():
                    for key in ("first_ps", "settled_ps", "reset_first_ps", "reset_settled_ps"):
                        errors[method]["data_ps"].append(row[key] - relays[relay][key])
                    for key in ("eval_opening_ps", "eval_closing_ps", "fast_opening_ps", "fast_closing_ps"):
                        errors[method]["clock_ps"].append(row[key] - relays[relay][key])
    archives = {name: digest(EVIDENCE / f"{name}.tar.xz") for name in (*TRAINING, *HOLDOUT)}
    source = Path(__file__).parent
    scripts = {name: digest(source / name) for name in (
        "wire_estimate.py", "pulse_schedule.py", "pulse_schedule.tcl", "schedule.py", "map.py", "sizes.py")}
    return dict(training=TRAINING, reference_placements=HOLDOUT, liberty_sha256=lib_hash,
                archive_sha256=archives, source_sha256=scripts,
                sta_version=subprocess.check_output(["sta", "-version"], text=True).strip(),
                cap_ff=dict(zip(("D", "E", "FAST"), caps)), settings=settings, min_period_ps=periods,
                errors={method: {key: _errors(values) for key, values in metrics.items()}
                        for method, metrics in errors.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--liberty", type=Path, default=Path(
        os.getenv("SKY130HD", route.OPENROAD / "test/sky130hd")) / mapper.TT)
    print(json.dumps(validate(parser.parse_args().liberty), indent=2))
