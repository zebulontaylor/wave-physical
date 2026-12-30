"""Measure the separately routed calibration controller and tile bridge."""

import argparse
import csv
import json
import math
import os
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT)]
from equiv.check import check
from pulse import check_pulses, REFERENCE_PS
from screen import CORNERS, PREFIX, check_annotation, digest, dump, run, synthesize

RTL = ROOT.parent / "wave-array/calibration/wave_clock.sv"
TOPS = {"wave_clock": "ref_clk", "wave_clock_bridge": "tile_clk"}
ASYNC = {"wave_clock": {"clk_locked", "drained"}, "wave_clock_bridge": {"run"}}
UNCERTAINTY = 20
PERCENT = (0, 1, 5)


def inventory(module, top):
    """Trace mapped Q pins and each primary input to their first D pins."""
    ports = module["ports"]
    clock = TOPS[top]
    starts, outputs = {"reg": set()}, set()
    for name, port in ports.items():
        if name == clock:
            continue
        for index, bit in enumerate(port["bits"]):
            label = name if len(port["bits"]) == 1 else f"{name}[{index}]"
            if port["direction"] == "input":
                starts[label] = {bit}
            else:
                outputs.add(label)
    flops, logic = {}, []
    for name, cell in module["cells"].items():
        pins = cell["connections"]
        if cell["type"].startswith(PREFIX + "dfxtp_"):
            if pins["CLK"] != ports[clock]["bits"]:
                raise ValueError(f"{name} uses another clock")
            flops[name] = pins["D"][0]
            starts["reg"].update(pins["Q"])
        else:
            inputs = {bits[0] for pin, bits in pins.items() if cell["port_directions"][pin] == "input"}
            logic.append((inputs, {bits[0] for bits in pins.values()} - inputs))
    groups = {"out": outputs}
    for source, bits in starts.items():
        size = -1
        while size != len(bits):
            size = len(bits)
            for inputs, driven in logic:
                if bits & inputs:
                    bits.update(driven)
        groups[source] = {name + "/D" for name, d in flops.items() if d in bits}
        if not groups[source]:
            raise ValueError(f"{source} reaches no register")
    for port in ASYNC[top]:
        first = groups.pop(port)
        if len(first) != 1 or first & groups["reg"]:
            raise ValueError(f"expected one first-stage synchronizer on {port}")
    return {name + "/CLK" for name in flops}, groups


def summarize(path, expected):
    """Use signed STA slacks at zero input/output delay and a 10 ns reference."""
    rows = {}
    with path.open() as f:
        for row in csv.DictReader(f, delimiter="\t"):
            key = row["group"], row["pin"], row["sense"], row["edge"]
            if key in rows:
                raise ValueError(f"duplicate check {key}")
            rows[key] = float(row["slack_ps"])
    keys = {(g, pin, sense, edge) for g, pins in expected.items() for pin in pins
            for sense in ("min", "max") for edge in ("rise", "fall")}
    if keys != rows.keys():
        raise ValueError(f"unexpected timing coverage {keys ^ rows.keys()}")

    def worst(group, pins, sense):
        return math.floor(min(rows[group, pin, sense, edge] for pin in pins for edge in ("rise", "fall")))

    pins = expected["reg"]
    return dict(data_floor_ps=REFERENCE_PS - worst("reg", pins, "max") + UNCERTAINTY,
                hold_slack_ps=worst("reg", pins, "min") - UNCERTAINTY,
                inputs={g: dict(hold_ps=UNCERTAINTY - worst(g, pins, "min"),
                                setup_ps=REFERENCE_PS - worst(g, pins, "max") + UNCERTAINTY)
                        for g, pins in expected.items() if g not in ("reg", "out")},
                outputs={pin: dict(early_ps=worst("out", [pin], "min"),
                                   late_ps=REFERENCE_PS - worst("out", [pin], "max"))
                         for pin in sorted(expected["out"])})


def measure(route, top, corner, lib, percent, clocks, expected):
    work = route / corner / str(percent)
    work.mkdir(parents=True, exist_ok=True)
    run(["sta", "-no_init", "-exit", str(HERE / "measure.tcl")], work, "sta.log",
        TOP=top, WAVE_CLOCK_PORT=TOPS[top], LIB=str(lib), NETLIST=str(route / "routed.v"),
        PARASITICS=str(route / "routed.spef"), PERCENT=str(percent))
    if ("Warning:" in (work / "sta.log").read_text() or (work / "limits.rpt").stat().st_size
            or (work / "period.rpt").stat().st_size):
        raise ValueError(f"inspect STA warnings, electrical or period constraints in {work}")
    check_annotation(work / "parasitics.rpt")
    pulse = check_pulses(work / "pulse.rpt", clocks, UNCERTAINTY, derated=bool(percent))
    row = summarize(work / "paths.tsv", expected)
    if row["hold_slack_ps"] < 0:
        raise ValueError(f"{work}: one-cycle hold violation")
    row.update(pulse_floor_ps=pulse["min_period_ps"], pulse_checks=pulse["checks"],
               min_period_ps=max(pulse["min_period_ps"], row["data_floor_ps"]))
    return row


def report(build, top, libs):
    folder = build / top
    route = build / "route" / top
    mapped = folder / "mapped.v"
    if ((folder / "rtl.sha256").read_text() != digest(RTL)
            or (route / "mapped.sha256").read_text().split()[0] != digest(mapped)):
        raise ValueError(f"{top}: changed RTL or mapping")
    log = (route / "openroad.log").read_text()
    area, = re.findall(r"^Design area ([0-9.]+) um\^2", log, re.MULTILINE)
    if f"ROUTE top={top} routed=1 drc=0 antenna=0" not in log:
        raise ValueError(f"{top}: no clean route")
    proof = check(top, mapped, route / "routed.v", libs[CORNERS[0]], routed=True)
    dump(route / "equivalence.json", proof)
    stats = json.loads((folder / "stats.json").read_text())["design"]
    design = json.loads((folder / "mapped.json").read_text())
    clocks, expected = inventory(design["modules"][top], top)
    if proof["registers"] != len(clocks):
        raise ValueError("inconsistent register count")
    corners = {c: {str(p): measure(route, top, c, lib, p, clocks, expected) for p in PERCENT}
               for c, lib in libs.items()}
    sta = (route / CORNERS[0] / "0/sta.log").read_text().split(" Copyright")[0]
    tools = dict(yosys=design["creator"], openroad=log.splitlines()[0].strip(), sta=sta)
    files = [mapped, route / "routed.v", route / "routed.spef", route / "route.tcl",
             route / "equivalence.json", HERE / "measure.tcl", *libs.values()]
    return dict(area_um2=float(area), mapped_area_um2=stats["area"],
                mapped_sequential_um2=stats["sequential_area"],
                mapped_combinational_um2=round(stats["area"] - stats["sequential_area"], 6),
                clock_sinks=len(clocks), endpoints=len(expected["reg"]), uncertainty_ps=UNCERTAINTY,
                core_um=100, or_seed=-1, threads=4, tools=tools, rtl_sha256=digest(RTL),
                sha256={f.name: digest(f) for f in files}, corners=corners)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--map", action="store_true")
    parser.add_argument("--build", type=Path, default=os.getenv("WAVE_BUILD_DIR", ROOT / "build/clock/default"))
    args = parser.parse_args()
    build = args.build.resolve()
    pdk = Path(os.environ["SKY130HD"]).resolve()
    libs = {c: pdk / (PREFIX + c + ".lib") for c in CORNERS}
    if args.map:
        for top in TOPS:
            folder = build / top
            folder.mkdir()
            (folder / "rtl.sha256").write_text(digest(RTL))
            synthesize(folder, top, RTL, libs[CORNERS[0]])
    else:
        result = {top: report(build, top, libs) for top in TOPS}
        dump(build / "results.json", result)
        print(build / "results.json")


if __name__ == "__main__":
    main()
