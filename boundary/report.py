"""Measure the registered FIFO, its enables and all forty result input windows."""

import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from boundary.run import CORE, HERE, RTL, TOP
from clock.report import summarize, UNCERTAINTY
from equiv.check import audit
from pulse import check_pulses
from screen import CORNERS, PREFIX, check_annotation, digest, dump, run
from trial import fingerprints, read, verify_hashes

def inventory(mod):
    """Trace each source to the first D or DE and Q-to-output endpoints."""
    ports = mod["ports"]
    bits = {"reg": set()}
    outs = {}
    for name, port in ports.items():
        if name == "clk":
            continue
        for index, bit in enumerate(port["bits"]):
            label = name if len(port["bits"]) == 1 else f"{name}[{index}]"
            if port["direction"] == "output":
                outs[label] = bit
            else:
                bits[label] = {bit}
    endpoints, clocks, logic = {}, set(), []
    for name, cell in mod["cells"].items():
        pins = cell["connections"]
        if cell["type"].startswith((PREFIX + "dfxtp_", PREFIX + "edfxtp_")):
            if pins["CLK"] != ports["clk"]["bits"]:
                raise ValueError(f"expected a common clock at {name}")
            clocks.add(name + "/CLK")
            bits["reg"].update(pins["Q"])
            for pin in ("D", "DE"):
                if pin in pins:
                    endpoints[name + "/" + pin] = pins[pin][0]
        else:
            inputs = {pin[0] for p, pin in pins.items() if cell["port_directions"][p] == "input"}
            logic.append((inputs, {p[0] for p in pins.values()} - inputs))
    groups = {}
    for source, nodes in bits.items():
        previous = -1
        while previous != len(nodes):
            previous = len(nodes)
            for inputs, outputs in logic:
                if nodes & inputs:
                    nodes.update(outputs)
        groups[source] = {pin for pin, bit in endpoints.items() if bit in nodes}
        if not groups[source]:
            raise ValueError(f"{source} drives no register")
    data = set().union(*(groups[f"result[{i}]"] for i in range(40)))
    if (len(clocks) != 218 or len(endpoints) != 418 or len(outs) != 43
            or len(data) != 200 or data & groups["reg"] or data | groups["reg"] != endpoints.keys()
            or not set(outs.values()) <= bits["reg"]
            or any(len(groups[f"result[{i}]"]) != 5 for i in range(40))):
        raise ValueError("expected a five-word, 40-bit boundary")
    groups["out"] = set(outs)
    return clocks, groups


def measure(route, lib, percent, clocks, groups, loaded=None):
    work = loaded or route / lib.stem.removeprefix(PREFIX) / str(percent)
    work.mkdir(parents=True, exist_ok=True)
    (work / "result_loads.rpt").unlink(missing_ok=True)
    run(["sta", "-threads", "1", "-no_init", "-exit", str(HERE / "measure.tcl")],
        work, "sta.log", TOP=TOP, LIB=str(lib), NETLIST=str(route / "routed.v"),
        PARASITICS=str(route / "routed.spef"), PERCENT=str(percent),
        LOADED_TILE=str(int(loaded is not None)))
    if ("Warning:" in (work / "sta.log").read_text() or (work / "limits.rpt").stat().st_size
            or (work / "period.rpt").stat().st_size):
        raise ValueError(f"inspect electrical constraints and STA warnings in {work}")
    check_annotation(work / "parasitics.rpt")
    pulse = check_pulses(work / "pulse.rpt", clocks, UNCERTAINTY, derated=bool(percent))
    row = summarize(work / "paths.tsv", groups)
    if row["hold_slack_ps"] < 0:
        raise ValueError(f"internal hold violation in {work}")
    _, setup = (work / "critical.rpt").read_text().split("Startpoint: ", 1)[1].split("Startpoint: ")
    start, end = re.match(r"(\S+) .*\nEndpoint: (\S+) ", setup).groups()
    row["setup_path"] = [start, end]
    row.update(pulse_floor_ps=pulse["min_period_ps"], pulse_checks=pulse["checks"],
               min_period_ps=max(pulse["min_period_ps"], row["data_floor_ps"]))
    return row


def report(base):
    folder, route = base / TOP, base / "route" / TOP
    libs = {c: Path(os.environ["SKY130HD"]).resolve() / (PREFIX + c + ".lib") for c in CORNERS}
    files = [RTL, libs[CORNERS[0]], *(folder / f for f in
             ("mapped.v", "mapped.json", "base.json", "plan.json", "stats.json"))]
    verify_hashes(files, read(base / "inputs.json"))
    files.extend(libs[c] for c in CORNERS[1:])
    if (route / "mapped.sha256").read_text().split()[0] != digest(folder / "mapped.v"):
        raise ValueError("mapped netlist changed")
    log = (route / "openroad.log").read_text()
    area, = re.findall(r"^Design area ([0-9.]+) um\^2", log, re.MULTILINE)
    if f"ROUTE top={TOP} routed=1 drc=0 antenna=0" not in log:
        raise ValueError("missing clean route")
    netlist = read(folder / "mapped.json")
    mapped = netlist["modules"][TOP]
    audit(read(folder / "plan.json")["edits"], read(folder / "base.json")["modules"][TOP], mapped, False)
    (route / "check.ys").write_text(f"""read_liberty -lib -ignore_miss_func "{libs[CORNERS[0]]}"
read_verilog -noautowire routed.v
hierarchy -check -top {TOP}
check -assert
write_json routed.json
""")
    run(["yosys", "check.ys"], route, "check.log")
    audit([], mapped, read(route / "routed.json")["modules"][TOP], True)
    clocks, groups = inventory(mapped)
    stats = read(folder / "stats.json")["modules"]["\\" + TOP]
    corners = {c: {str(p): measure(route, lib, p, clocks, groups) for p in (0, 5)}
               for c, lib in libs.items()}
    files += [route / f for f in ("routed.v", "routed.spef", "route.tcl", "routed.def")]
    files += [HERE / "measure.tcl"]
    sta_version = (route / CORNERS[0] / "0/sta.log").read_text().split(" Copyright")[0]
    return dict(top=TOP, rtl_top="wave_boundary", width=40, k=2, depth=5,
                area_um2=float(area), mapped_area_um2=stats["area"],
                mapped_sequential_um2=stats["sequential_area"], core_um=CORE,
                clock_sinks=len(clocks), register_endpoints=len(groups["reg"]),
                input_slew_ps=100, output_load_ff=3, uncertainty_ps=UNCERTAINTY,
                yosys=netlist["creator"], openroad=log.splitlines()[0].strip(), sta=sta_version,
                sha256=fingerprints(files), corners=corners)


if __name__ == "__main__":
    path = Path(sys.argv[1]).resolve()
    dump(path / "results.json", report(path))
    print(path / "results.json")
