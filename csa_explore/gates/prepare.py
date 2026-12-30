"""Export a routed carry-save storage variant at 50% clock duty.

Run after the storage screen with SKY130HD set. For example, from wave-physical

    python3 -B csa_explore/gates/prepare.py latchpad csax_latchpad_a --tt 3200 --ff 2000 --ss 14000
    ../wave-lab/scripts/cae.sh wave-gate csax_latchpad_a

Run midpoints.py with the export and the printed CAE log directory.
Choose operating periods from digital.json. This exporter accepts the
wider signed bounds in storage.json to reproduce early overwrites.
The gate timing.json records raw arrivals at the 10 ns reference clock
and D-pin margins for the trace checker.
"""

import argparse
import fcntl
import math
import os
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from gate import trial, models, check, launch
from screen import CORNERS, PREFIX, dump, digest, run

TOP = "dot4csa_wave"
LATCH = PREFIX + "dlxtp_1"
FALL = PREFIX + "dfrtn_1"
TIE = PREFIX + "conb_1"
MODELS = {
    LATCH: """module sky130_fd_sc_hd__dlxtp_1(input D, GATE, output Q);
    reg sample;
    always @(D or GATE) begin
        case (GATE)
            1'b1: sample <= D;
            default: ;
        endcase
    end
    assign Q = sample;
    specify
        (D => Q) = (1, 1);
        (posedge GATE => (Q : D)) = (1, 1);
    endspecify
endmodule""",
    FALL: """module sky130_fd_sc_hd__dfrtn_1(input D, CLK_N, RESET_B, output Q);
    reg sample;
    always @(negedge CLK_N or negedge RESET_B) sample <= RESET_B ? D : 1'b0;
    assign Q = sample;
    specify
        (negedge CLK_N => (Q : D)) = (1, 1);
        (negedge RESET_B => (Q : 1'b0)) = (1, 1);
    endspecify
endmodule""",
    TIE: """module sky130_fd_sc_hd__conb_1(output HI, LO);
    assign HI = 1'b1;
    assign LO = 1'b0;
endmodule""",
}


def generate(lib, kinds):
    tagged, model = models.generate(lib, kinds - MODELS.keys())
    for kind in sorted(kinds & MODELS.keys()):
        cell, = [m[0] for m in models.CELL.finditer(tagged) if m[1] == kind]
        pins = dict(models.PIN.findall(cell))
        attr = models._attribute
        if kind == TIE:
            if {p: attr(group, "function") for p, group in pins.items()} != {"HI": "1", "LO": "0"}:
                raise ValueError("unexpected constant cell")
        else:
            attrs = ({"enable": "GATE", "data_in": "D"} if kind == LATCH else
                     {"clocked_on": "!CLK_N", "clear": "!RESET_B", "next_state": "D"})
            arcs = {"GATE": "rising_edge", "D": "combinational"} if kind == LATCH else {
                "CLK_N": "falling_edge", "RESET_B": "clear"}
            paths = models.ARC.findall(pins["Q"])
            if (any(attr(cell, k) != v for k, v in attrs.items()) or attr(pins["Q"], "function") != "IQ"
                    or len(paths) != len(arcs) or any(re.search(r"\b(when|sdf_cond)\s*:", p) for p in paths)
                    or {attr(p, "related_pin"): attr(p, "timing_type") for p in paths} != arcs):
                raise ValueError(f"unexpected Liberty function or paths on {kind}")
        model += MODELS[kind] + "\n"
    return tagged, model


def clock(mode, bit):
    return "CLK" if bit < 4 else ("GATE" if mode == "latch" else "CLK_N")


def banks(cells, mode):
    mid = [f"store_{i}" for i in range(10)]
    io = {i: v for i, v in cells.items() if i not in mid}
    info = trial.interface(TOP, io)
    if mode == "fall":
        kind, pins = cells["tie_reset"]
        if kind != TIE or set(pins) != {"HI"}:
            raise ValueError("expected a constant high reset source")
    for i, inst in enumerate(mid):
        kind, pins = cells[inst]
        expected = PREFIX + "dfxtp_1" if i < 4 else LATCH if mode == "latch" else FALL
        if (kind != expected or clock(mode, i) not in pins
                or pins["Q"] != cells[info["captures"][i]][1]["D"]
                or kind == FALL and pins["RESET_B"] != cells["tie_reset"][1]["HI"]):
            raise ValueError(f"{inst}: unexpected storage or connection")
    info.update(storage=mode, middles=mid, annotation={})
    return info


def endpoint_rows(work, info):
    # Raw 10 ns OpenSTA arrivals are for trace identification only. Latch
    # transparency and half-cycle paths need the separate storage screen.
    arrivals = {s[0]: list(map(float, s[1:])) for s in
                (line.split() for line in (work / "arrivals.tsv").read_text().splitlines())}
    raw = (work / "arcs.sdf").read_text()
    rows = []
    for inst in info["middles"] + info["captures"]:
        high = inst in info["middles"][4:]
        ref = "negedge " + clock(info["storage"], 4) if high else "posedge CLK"
        section, = [s for s in raw.split("\n (CELL\n") if f"(INSTANCE {inst})" in s]
        for idx, (sense, edge) in enumerate(zip(launch.EDGES, ("rise", "fall"))):
            pin = inst + "/D"
            early, late = arrivals[pin][idx::2]
            margins = {}
            for check_type in ("SETUP", "HOLD"):
                triple, = re.findall(rf"\({check_type} \({sense} D\) \({ref}\) \(([-.\d:]+)\)", section)
                margins[check_type.lower() + "_ps"] = math.ceil(1000 * max(map(float, triple.split(":"))))
            rows.append(dict(name=f"{pin}:{edge}", early_ps=math.floor(early * 1000),
                             late_ps=math.ceil(late * 1000), **margins))
    return rows


def export(out, route, cells, info, corner, lib, period):
    tag = corner[:2]
    work = out / tag
    work.mkdir()
    tagged, model = generate(lib, {kind for kind, _ in cells.values()})
    with TemporaryDirectory(dir=work) as tmp:
        copy = Path(tmp) / lib.name
        copy.write_text(tagged)
        run(["sta", "-no_init", "-exit", str(HERE / "export.tcl")], work, "sta.log",
            TOP=TOP, LIB=str(copy), NETLIST=str(route / "routed.v"),
            PARASITICS=str(route / "routed.spef"))
    if (work / "arrivals.tsv").read_bytes() != (route / "storage" / corner / "arrivals.tsv").read_bytes():
        raise ValueError(f"tagged Liberty changed pin arrivals in {corner}")
    if "Warning:" in (work / "sta.log").read_text() or (work / "limits.rpt").stat().st_size:
        raise ValueError(f"check warnings or limits in {work}")
    outputs = dict(re.findall(r"module (\w+)\([^\n]+output ([XY])\);", model))
    missing = [i + "/" + outputs[k] for i, (k, p) in cells.items() if re.fullmatch("clkload[0-9]+", i)
               and set(p) == {"A"}]
    if info["storage"] == "fall":
        missing.append("tie_reset/LO")
    lines = (work / "parasitics.rpt").read_text().splitlines()
    if (lines[0] != f"Found {len(missing)} unannotated drivers."
            or lines[-1] != "Found 0 partially unannotated drivers."
            or sorted(s.strip() for s in lines[1:-1]) != sorted(missing)):
        raise ValueError("unexpected missing parasitics")
    raw = (work / "raw.sdf").read_text()
    annotated = raw
    for pin in (["GATE"] if info["storage"] == "latch" else ["CLK_N", "RESET_B"]):
        edge = "posedge" if pin == "GATE" else "negedge"
        if raw.count(f"(IOPATH {pin} Q ") != 6:
            raise ValueError(f"expected six {pin} paths")
        annotated = annotated.replace(f"(IOPATH {pin} Q ", f"(IOPATH ({edge} {pin}) Q ")
    sdf, coverage = trial.delays(annotated, cells, info["captures"], model)
    if coverage["flops"] != 52:
        raise ValueError("expected 52 clock sinks")
    path = out / (tag + ".sdf")
    path.write_text(sdf)
    coverage.update(raw_sdf_sha256=digest(work / "raw.sdf"), sdf_sha256=digest(path))
    if period:
        clocks = check.clock_insertions(sdf, info["launches"] + info["captures"])
        coverage["launch"] = launch.margins(launch.requirements(raw, info["launches"]), clocks,
                                            info["captures"][0], period, 20, 0, 0)
        if not coverage["launch"]["passed"]:
            raise ValueError(f"{tag} launch margin failed")
    info["annotation"][tag] = coverage
    return model, dict(name=corner, endpoints=endpoint_rows(work, info))


def check_screen(info, cases):
    route = ROOT / info["route"]
    screen = check.read(route / "storage.json")
    if (screen["top"] != TOP or screen["uncertainty_ps"] != 20 or screen["guard_ps"] != 20
            or not screen["mode"].startswith(info["storage"])
            or any(screen["sha256"][p] != h for p, h in info["source_sha256"].items())):
        raise ValueError("gate inputs differ from the storage screen")
    for tag, period, _ in cases:
        c, = [name for name in CORNERS if name.startswith(tag + "_")]
        data = screen["corners"][c]
        bounds = data["duty_50"]
        if (not bounds["feasible"] or not bounds["min_period_ps"] <= period <= bounds["max_period_ps"]
                or period < max(data["internal_floor_ps"], bounds["pulse_floor_ps"])):
            raise ValueError(f"{tag}: {period} ps is outside the 50% duty window")
        for name in ("arrivals.tsv", "arcs.sdf", "checks.json"):
            if digest(route / "storage" / c / name) != data["sha256"][name]:
                raise ValueError(f"{tag}: stale {name} in storage screen")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=("latch", "fall", "latchpad", "fallpad",
                                         "latchlean", "latchleanpad", "latchleanfix"))
    parser.add_argument("name", help="fresh export directory under build/gate")
    parser.add_argument("--trial", help="directory under build/trials (default: csax_MODE)")
    for c in CORNERS:
        parser.add_argument("--" + c[:2], type=int, metavar="PS")
    args = parser.parse_args()
    if not re.fullmatch("csax_" + args.mode + r"\w*", args.name):
        parser.error("use csax_MODE with optional suffix")
    cases = [[c[:2], getattr(args, c[:2]), 2] for c in CORNERS if getattr(args, c[:2])]
    if not cases:
        parser.error("select at least one corner")
    name = args.trial or "csax_" + args.mode
    if not re.fullmatch(r"csax_\w+", name):
        parser.error("expected csax_ trial name")
    route = ROOT / "build/trials" / name / "route" / TOP
    if check.read(route / "storage.json")["mode"] != args.mode:
        parser.error("trial storage mode differs from requested variant")
    out = ROOT / "build/gate" / args.name
    cells = trial.inventory((route / "routed.v").read_text())
    info = banks(cells, "latch" if args.mode.startswith("latch") else "fall")
    libs = {c: Path(os.environ["SKY130HD"]).resolve() / f"{PREFIX}{c}.lib" for c in CORNERS}
    files = [route / "routed.v", route / "routed.spef", *libs.values()]
    info.update(route=os.path.relpath(route, ROOT), source_sha256={p.name: digest(p) for p in files})
    check_screen(info, cases)
    out.mkdir(parents=True, exist_ok=False)
    timing = dict(uncertainty_ps=20, corners=[])
    model = None
    with open("/tmp/wavepipe-csa-explore.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for corner, lib in libs.items():
            generated, rows = export(out, route, cells, info, corner, lib, getattr(args, corner[:2]))
            if model and generated != model:
                raise ValueError(f"cell models changed in {corner}")
            model = generated
            timing["corners"].append(rows)
    if any(info["source_sha256"][p.name] != digest(p) for p in files):
        raise ValueError("route or Liberty changed")
    check.validate(timing)
    dump(out / "timing.json", timing)
    shutil.copyfile(route / "routed.v", out / "routed.v")
    (out / "cells.v").write_text(model)
    probes = [f"{inst}/{pin}" for inst in info["middles"] for pin in cells[inst][1]]
    source = trial.probe(trial.bench(args.name, info), cells, probes)
    (out / "gate_tb.sv").write_text(source)
    info["probes"] = probes
    info["sha256"] = {p: digest(out / p) for p in ("routed.v", "cells.v", "gate_tb.sv", "timing.json")}
    dump(out / "manifest.json", info)
    dump(out / "cases.json", cases)
    print(out, cases)


if __name__ == "__main__":
    main()
