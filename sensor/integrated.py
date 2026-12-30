#!/usr/bin/env python3
"""Route a single reference clock domain with the monitor and its controller."""

import argparse
import csv
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import screen
from clock import report as clock
from equiv.check import check as equivalence
from sensor.check import (CORNERS, HERE, HALF_ERROR_PS, PERIOD_ERROR_PS, REFERENCE_PS, SOURCE,
                          UNCERTAINTY_PS, check_integrated, guarded_reading)

TOP = "monitor_control_wave"
WRAPPER = HERE / (TOP + ".v")
CONTROLLER = ROOT.parent / "wave-array/calibration/wave_clock.sv"
CORE_UM = 100


def route_pair(base, tt):
    controller = base / "wave_clock"
    mapped = base / TOP
    controller.mkdir()
    mapped.mkdir()
    screen.synthesize(controller, "wave_clock", CONTROLLER, tt)
    (mapped / "map.ys").write_text(f'''read_liberty -lib -ignore_miss_func "{tt}"
read_verilog -noautowire ../wave_clock/mapped.v "{SOURCE}" "{WRAPPER}"
hierarchy -check -top {TOP}
flatten -noscopeinfo -separator _
clean -purge
check -assert
write_verilog -noattr -noexpr mapped.v
write_json mapped.json
''')
    screen.run(["yosys", "map.ys"], mapped, "yosys.log")
    subprocess.run([ROOT / "route/run.sh", "--top", TOP], check=True, env={
        **os.environ, "WAVE_BUILD_DIR": str(base), "WAVE_CORE_UM": str(CORE_UM),
        "WAVE_CLOCK_PORT": "clk", "WAVE_LAUNCH_STAGES": "0"})


def measure(route, corner, lib, percent, clocks, groups, taps):
    work = route / corner / str(percent)
    work.mkdir(parents=True, exist_ok=True)
    screen.run(["sta", "-no_init", "-exit", str(HERE / "interface.tcl")], work, "sta.log",
               TOP=TOP, WAVE_CLOCK_PORT="clk", PERCENT=str(percent), LIB=str(lib),
               NETLIST=str(route / "routed.v"), PARASITICS=str(route / "routed.spef"))
    if ("Warning:" in (work / "sta.log").read_text() or (work / "limits.rpt").stat().st_size
            or (work / "period.rpt").stat().st_size):
        raise ValueError(f"inspect STA warnings or electrical limits in {work}")
    screen.check_annotation(work / "parasitics.rpt")
    pulse = screen.check_pulses(work / "pulse.rpt", clocks, UNCERTAINTY_PS, derated=bool(percent))
    # Verify complete register and I/O path coverage, then separate the
    # two intentional flight times from ordinary one-cycle timing.
    summary = clock.summarize(work / "paths.tsv", groups)
    with (work / "paths.tsv").open() as f:
        paths = {(row["pin"], row["sense"], row["edge"]): math.floor(float(row["slack_ps"]))
                 for row in csv.DictReader(f, delimiter="\t") if row["group"] == "reg"}
    sensors = {"sensor_sample0/D", "sensor_sample1/D"}
    bounds = {f"{pin.removeprefix('sensor_')}:{edge}":
              (paths[pin, "min", edge], REFERENCE_PS - paths[pin, "max", edge])
              for pin in sorted(sensors) for edge in ("rise", "fall")}
    reading = guarded_reading(bounds, pulse["min_period_ps"])

    def slack(pins):
        def worst(sense):
            return min(paths[pin, sense, edge] for pin in pins
                       for edge in ("rise", "fall")) - UNCERTAINTY_PS
        return dict(setup_ps=worst("max") - PERIOD_ERROR_PS, hold_ps=worst("min"))

    regular = slack(groups["reg"] - sensors)
    if min(regular.values()) < 0:
        raise ValueError(f"{work} controller path violation {regular}")
    return dict(controller=regular, probe=slack({"sensor_launch/D"}), taps=slack(taps),
                sensor=reading, tap_bounds_ps=bounds, pulse_checks=pulse["checks"],
                inputs=summary["inputs"], outputs=summary["outputs"])


def analyze(base, libs):
    mapped = base / TOP / "mapped.v"
    route = base / "route" / TOP
    if (route / "mapped.sha256").read_text().split()[0] != screen.digest(mapped):
        raise ValueError("mapping changed after routing")
    log = (route / "openroad.log").read_text()
    area, = re.findall(r"^Design area ([0-9.]+) um\^2", log, re.M)
    if f"ROUTE top={TOP} routed=1 drc=0 antenna=0" not in log:
        raise ValueError("expected a clean integrated route")
    proof = equivalence(TOP, mapped, route / "routed.v", libs[CORNERS[0]], routed=True)
    screen.dump(route / "equivalence.json", proof)
    module = json.loads((base / TOP / "mapped.json").read_text())["modules"][TOP]
    # Use the same port convention as the standalone controller inventory.
    module["ports"]["ref_clk"] = module["ports"].pop("clk")
    clocks, groups = clock.inventory(module, "wave_clock")
    cells = module["cells"]
    samples = {cells[f"sensor_sample{i}"]["connections"]["Q"][0] for i in range(2)}
    taps = {name + "/D" for name, cell in cells.items()
            if cell["type"].startswith(screen.PREFIX + "dfxtp_")
            and cell["connections"]["D"][0] in samples}
    if len(taps) != 2 or len(clocks) != proof["registers"] or len(groups["reg"]) != len(clocks) - 2:
        raise ValueError("unexpected register or synchronizer inventory")

    corners = {c[:2]: {str(p): measure(route, c, lib, p, clocks, groups, taps)
                       for p in (0, 5)} for c, lib in libs.items()}
    files = [CONTROLLER, SOURCE, WRAPPER, mapped, route / "routed.v", route / "routed.spef",
             route / "route.tcl", route / "equivalence.json", HERE / "interface.tcl",
             clock.HERE / "measure.tcl", *libs.values()]
    tools = dict(yosys=proof["yosys"], openroad=log.splitlines()[0].strip(),
                 sta=(route / CORNERS[0] / "0/sta.log").read_text().split(" Copyright")[0])
    result = dict(top=TOP, tools=tools, reference_ps=REFERENCE_PS, uncertainty_ps=UNCERTAINTY_PS,
                  period_error_ps=PERIOD_ERROR_PS, half_error_ps=HALF_ERROR_PS,
                  core_um=CORE_UM, area_um2=float(area), threads=4, or_seed=-1,
                  clock_sinks=len(clocks), one_cycle_endpoints=len(groups["reg"]) - 2,
                  sha256={p.name: screen.digest(p) for p in files}, corners=corners)
    check_integrated(result)
    screen.dump(base / "integrated.json", result)
    print(base / "integrated.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", help="fresh subdirectory under build/sensor/")
    args = parser.parse_args()
    if not os.getenv("SKY130HD") or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*", args.name):
        parser.error("set SKY130HD and choose a trial name with letters, digits, _ or -")
    base = ROOT / "build/sensor" / args.name
    pdk = Path(os.environ["SKY130HD"]).resolve()
    libs = {c: pdk / f"{screen.PREFIX}{c}.lib" for c in CORNERS}
    try:
        sources = [CONTROLLER, SOURCE, WRAPPER, *libs.values()]
        original = [screen.digest(p) for p in sources]
        base.mkdir(parents=True)
        route_pair(base, libs[CORNERS[0]])
        if [screen.digest(p) for p in sources] != original:
            raise ValueError("source or library changed during route")
        analyze(base, libs)
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
