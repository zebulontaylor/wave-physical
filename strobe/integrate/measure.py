"""Measure each static code with propagated clocks on the joint SPEF."""

import csv
import math
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from . import ROOT, screen
from gate import launch, models, trial
from gate.inertial import quiet
from replay import routed
from strobe import build
from calibration import programmable


def script(path):
    # Keep the trial's measurement commands identical after constraining the mux.
    source = (ROOT / "scripts/measure.tcl").read_text()
    before, after = source.split("set_cmd_units -time ns\n")
    path.write_text(before + """set_cmd_units -time ns
for {set i 0} {$i < 3} {incr i} {
    set_case_analysis [expr {($env(CODE) >> $i) & 1}] [get_ports [format {code[%d]} $i]]
}
""" + after + "\nwrite_sdf -no_timestamp -include_typ -digits 6 raw.sdf\n")


def export(raw, cells, captures, verilog, static):
    # Only the strobe's select bits are static. Keep every selectable data arc.
    def remove_select(match):
        section = match[0]
        kind = re.search(r'\(CELLTYPE "([^"]+)"\)', section)[1]
        if kind not in static:
            return section
        section, removed = re.subn(r"^    \(IOPATH S [XY] .*\n", "", section, flags=re.M)
        if removed != 2:
            raise ValueError(f"expected two static select arcs on {kind}")
        return section

    raw = re.sub(r"^ \(CELL\n.*?^ \)\n", remove_select, raw, flags=re.S | re.M)
    return trial.delays(raw, cells, captures, verilog)


@lru_cache(maxsize=1)
def parse_data(data):
    # Multiple codes often have identical data arcs. The filtered graph
    # has no dummy clock loads and needs no adjacent netlist.
    return routed.read_raw(Path(__file__).with_name("data.sdf"), text=data)


def data_circuit(work, sdf, launches, captures, internal, *, save=False):
    """Keep the data cone and discard the clock and control arcs."""
    outputs = {row["name"] for row in internal}
    sources = {name + "/Q" for name in launches}
    receivers = {name + "/D" for name in captures}
    keep = outputs | sources
    instances = {pin.split("/")[0] for pin in keep | receivers}

    def record(match):
        name = re.search(r"\(INSTANCE (\w+)\)", match[0])
        return match[0] if not name or name[1] in instances else ""

    data = re.sub(r"^ \(CELL\n.*?^ \)\n", record, sdf, flags=re.S | re.M)
    data = re.sub(r"^    \(INTERCONNECT (\S+) .*\n",
                  lambda m: m[0] if m[1] in keep else "", data, flags=re.M)
    path = work / "data.sdf"
    if save:
        path.write_text(data)
    gates, flops, _ = parse_data(data)
    if set(flops) != set(launches) | set(captures) or not receivers <= gates.keys():
        raise ValueError("missing data endpoints in SDF")
    return routed.Circuit(dict.fromkeys(sources), list(gates.values()), dict.fromkeys(receivers, 0))


def directional(work, sdf, launches, captures, internal, uncertainty):
    circuit = data_circuit(work, sdf, launches, captures, internal, save=True)
    edges = quiet.arrivals(work / "internal.tsv", internal)
    worst = quiet.inspect(circuit, internal, 10000, uncertainty, edges)[0]
    return dict(source=worst["source"], sink=worst["sink"],
                threshold_fs=worst["nominal_threshold_fs"])


def normalization(rows):
    shifts = (math.ceil(Decimal(r["capture_latency_ps"]) - Decimal(r["arrival_ps"])) for r in rows)
    return max(0, max(shifts, default=0))


def relative_endpoints(work, expected):
    """Preserve signed setup and hold budgets even when capture is later than D."""
    path = work / "paths.tsv"
    with path.open() as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    shift = normalization(rows)
    if shift > 0:
        # The trial format requires nonnegative arrivals. Move the same
        # whole-ps offset into both signed library checks, preserving slack.
        path = work / "normalized.tsv"
        with path.open("w") as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0], delimiter="\t")
            writer.writeheader()
            for row in rows:
                row["arrival_ps"] = Decimal(row["arrival_ps"]) + shift
                row["margin_ps"] = Decimal(row["margin_ps"]) + (shift if row["sense"] == "min" else -shift)
                writer.writerow(row)
    return screen.endpoints(path, expected)


def measure(folder, lib, inventory, guard, uncertainty, name):
    endpoints, logic, clocks = inventory
    captures = sorted(p.split("/")[0] for p in endpoints)
    launches = sorted({p.split("/")[0] for p in clocks} - set(captures))
    cells = trial.inventory((folder / "routed.v").read_text())
    kinds = {kind for n, (kind, _) in cells.items() if not n.startswith("wp_strobe_mux")}
    static = {kind for kind, _ in cells.values()} - kinds
    tagged, model = models.generate(lib, kinds)
    model += build.models({n: c for n, c in cells.items() if c[0] in static})
    if (folder / "cells.v").exists() and (folder / "cells.v").read_text() != model:
        raise ValueError(f"{name}: generated cell model differs across corners")
    (folder / "cells.v").write_text(model)
    rows = []
    with TemporaryDirectory(dir=folder) as temp:
        tagged_lib = Path(temp) / lib.name
        tagged_lib.write_text(tagged)
        for code in range(8):
            work = folder / name / str(code)
            work.mkdir(parents=True)
            screen.run(["sta", "-no_init", "-exit", str(folder / "measure.tcl")], work, "sta.log",
                       TOP=folder.name, NETLIST=str(folder / "routed.v"), LIB=str(tagged_lib),
                       PARASITICS=str(folder / "routed.spef"), INTERNAL="1", CODE=str(code),
                       WAVE_CLOCK_PORT="clk")
            if "Warning:" in (work / "sta.log").read_text() or (work / "limits.rpt").read_text().strip():
                raise ValueError(f"{work}: inspect STA warnings or electrical limits")
            screen.check_annotation(work / "parasitics.rpt")
            pulse = screen.check_pulses(work / "pulse.rpt", clocks, uncertainty)
            clock = screen.clock_ranges(work / "clock.tsv", clocks, endpoints)
            internal = screen.internals(work / "internal.tsv", logic, guard)
            raw = (work / "raw.sdf").read_text()
            sdf, coverage = export(raw, cells, captures, model, static)
            (work / "routed.sdf").write_text(sdf)
            threshold = directional(work, sdf, launches, captures, internal, uncertainty)
            checks = launch.requirements(raw, launches)
            with (work / "clock.tsv").open() as f:
                latencies = {r["pin"].split("/")[0]: round(Decimal(r["rise_max_ns"]) * 1000000)
                             for r in csv.DictReader(f, delimiter="\t")}
            reference = launches[0]

            def aperture(tag, period, jitter, drift):
                return launch.margins(checks, latencies, reference, period, uncertainty, jitter, drift)

            pins = relative_endpoints(work, endpoints)
            corner = dict(name=name, endpoints=pins, internal=internal)
            screen.dump(work / "timing.json", dict(uncertainty_ps=uncertainty, corners=[corner]))
            need, nodes = programmable.requirements(corner, uncertainty, pulse["min_period_ps"],
                                                    threshold, aperture, 0, None,
                                                    sample_at_edge=True)
            rows.append(dict(code=code, clock=clock, pulse=pulse, needs_fs=need, nodes=nodes,
                             drive_reference=reference + "/CLK", annotation=coverage,
                             timing_sha256=screen.digest(work / "timing.json"),
                             internal_sha256=screen.digest(work / "internal.tsv"),
                             paths_sha256=screen.digest(work / "paths.tsv"),
                             pulse_sha256=screen.digest(work / "pulse.rpt"),
                             clock_sha256=screen.digest(work / "clock.tsv"),
                             raw_sdf_sha256=screen.digest(work / "raw.sdf"),
                             drive_clock_fs=latencies[reference],
                             sdf_sha256=screen.digest(work / "routed.sdf")))
    return rows
