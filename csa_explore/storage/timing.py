"""Check each result bit against launch n and the overwrite from launch n+1."""
import argparse
from pathlib import Path
import re
from route import CORNERS, MODES, SOURCE, dump, read, run, settings
from screen import digest
from limits import MARGIN, physical, window
from audit import verify
from checks import check_constraints

HERE = Path(__file__).resolve().parent
PERIOD = {"tt": 3200, "ff": 2000, "ss": 12800}


def summarize(mode, lib, corner, route, top, mod):
    work = route / "storage" / corner
    work.mkdir(parents=True, exist_ok=True)
    run(["sta", "-no_init", "-exit", str(HERE / "pins.tcl")], work, "sta.log",
        TOP=top, NETLIST=str(route / "routed.v"), PARASITICS=str(route / "routed.spef"), LIB=str(lib))
    result, widths = physical(work, mod)
    period = PERIOD[corner[:2]]
    if mode.endswith("pad") and corner.startswith("ss"):
        period = 14000
    if "lean" in mode:
        period = {"tt": 3400, "ff": 2100, "ss": 14700}[corner[:2]]
    result["period_ps"] = period
    for percent in (45, 50, 55):
        duty = percent / 100
        checks = check_constraints(work, mode, duty, period)
        result[f"duty_{percent}"] = window(checks, widths, duty, result["internal_floor_ps"])
        if percent == 50:
            rows = checks
    dump(work / "checks.json", rows)
    result["setup_slack_ps"] = min(r["setup_slack_ps"] for r in rows)
    result["hold_slack_ps"] = min(r["hold_slack_ps"] for r in rows if r["hold_ps"] is not None)
    if mode.startswith("latch"):
        result["reopen_hold_ps"] = min(r["hold_slack_ps"] for r in rows if r["path"] == "open")
    result["sha256"] = {p.name: digest(p) for p in work.iterdir()
                        if p.is_file() and p.name != "digital_checks.json"}
    print(mode, corner, result["duty_50"])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=MODES)
    parser.add_argument("name")
    args = parser.parse_args()
    build, top, libs = settings(args.mode, args.name)
    folder = build / top
    route = build / "route" / top
    mod = verify(build, top, args.mode, libs[CORNERS[0]])
    log = (route / "openroad.log").read_text()
    if f"ROUTE top={top} routed=1 drc=0 antenna=0" not in log:
        raise ValueError("incomplete route")
    netlist = (route / "routed.v").read_text()
    files = [SOURCE, *libs.values(), HERE / "pins.tcl", folder / "base.v", folder / "plan.json",
             folder / "mapped.v", folder / "mapped.json", route / "route.tcl", route / "openroad.log",
             route / "routed.v", route / "routed.spef"]
    corners = {c: summarize(args.mode, lib, c, route, top, mod) for c, lib in libs.items()}
    sta_log = route / "storage" / CORNERS[0] / "sta.log"
    info = dict(top=top, mode=args.mode, core_um=130, or_seed=-1, threads=4,
                uncertainty_ps=MARGIN, guard_ps=MARGIN, corners=corners,
                tools=dict(yosys=read(folder / "mapped.json")["creator"],
                           openroad=log.splitlines()[0].strip(), sta=sta_log.read_text().split(" Copyright")[0]),
                area_um2=float(re.search(r"^Design area ([0-9.]+) um", log, re.M)[1]),
                delay_cells=sum(n.startswith("wp_delay_") for n in mod["cells"]),
                clock_sinks=sum("Q" in c["connections"] for c in mod["cells"].values()),
                clock_buffers=len(re.findall(r"\bclkbuf_\w+\s*\(", netlist)),
                clock_dummy_loads=len(re.findall(r"\bclkload\d+\s*\(", netlist)),
                sha256={f.name: digest(f) for f in files})
    dump(route / "storage.json", info)


if __name__ == "__main__":
    main()
