#!/usr/bin/env python3
"""Prepare a routed trial for the fixed-period or calibrated gate bench."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from gate import custom, models
from screen import CORNERS, PREFIX, check_annotation, digest, dump, run

CLOCK = """    initial begin
        clk = 0;
        #50001;
        forever begin
            clk = ~clk;
            #(period_ps / 2.0);
        end
    end"""
SETUP = """        if (!$value$plusargs("period_ps=%d", period_ps) ||
            !$value$plusargs("expect_cycles=%d", latency) ||
            !$value$plusargs("trace=%s", trace))
            $fatal(1, "Need period_ps, expect_cycles and trace plusargs");
        if (period_ps <= 0 || (latency != 1 && latency != 2))
            $fatal(1, "Invalid clock period or expected latency");"""
ANNOTATIONS = """`ifdef CORNER_TT
        $sdf_annotate("../gate/@TRIAL@/tt.sdf", dut, , , "MAXIMUM");
`elsif CORNER_FF
        $sdf_annotate("../gate/@TRIAL@/ff.sdf", dut, , , "MAXIMUM");
`elsif CORNER_SS
        $sdf_annotate("../gate/@TRIAL@/ss.sdf", dut, , , "MAXIMUM");
`else
        $fatal(1, "Missing corner");
`endif"""

DOT = """for (int i = 0; i < 4; i++)
            answer += word[4*i +: 4] * word[16+4*i +: 4];"""
HAMMING = """for (int i = 0; i < 4; i++)
            answer[2*i +: 2] = $countones(word[3*i +: 3] ^ word[12+3*i +: 3]);"""
TILE = """for (int r = 0; r < 2; r++)
            for (int c = 0; c < 2; c++)
                for (int i = 0; i < 4; i++)
                    answer[10*(2*r+c) +: 10] += word[16*r+4*i +: 4] * word[32+16*c+4*i +: 4];"""
# Ports are listed in increasing order of significance within a stimulus word.
DESIGNS = {
    "small_hd_wave": (["a", "b"], 12, "result", 8, HAMMING),
    "small_hd_pipe": (["a", "b"], 12, "result", 8, HAMMING),
    "dot4_wave": (["a", "b"], 16, "sum", 10, DOT),
    "dot4_pipe": (["a", "b"], 16, "sum", 10, DOT),
    "dot4cut_pipe": (["a", "b"], 16, "sum", 10, DOT),
    "dot4csa_wave": (["a", "b"], 16, "sum", 10, DOT),
    "dot4csa_pipe": (["a", "b"], 16, "sum", 10, DOT),
    "dot4csa_low3_pipe": (["a", "b"], 16, "sum", 10, DOT),
    **{f"dot4csa_{variant}_wave": (["a", "b"], 16, "sum", 10, DOT)
       for variant in ("group", "sym", "group_sym", "mux", "group_mux")},
    "dot4compact_wave": (["a", "b"], 16, "sum", 10, DOT),
    "tiled_wave": (["rows", "cols"], 32, "sums", 40, TILE),
    "tiledcsa_wave": (["rows", "cols"], 32, "sums", 40, TILE),
    "tiledcompact_wave": (["rows", "cols"], 32, "sums", 40, TILE),
    "tiledcompact_pipe": (["rows", "cols"], 32, "sums", 40, TILE),
    "parity_wave": (["data"], 64, "result", 1, "answer = ^word;"),
}
PARITY = """stream[0] = 0;
        for (int i = 1; i <= N; i++) stream[i] = stream[i-1] ^ (64'b1 << (i-1));
        state = Seed;
        for (int i = N+1; i < Words; i++) begin
            state = advance(state);
            stream[i] = state;
        end"""
ARITHMETIC = """state = Seed;
        for (int i = 0; i < Words; i++) begin
            if (i < 16)
                stream[i] = i[0] ? FULL_SCALE : '0;
            else if (i < 16 + N)
                stream[i] = 1 << (i-16);
            else if (i < 16 + 2*N)
                stream[i] = ~(1 << (i-16-N));
            else if (i < 32 + 2*N)
                stream[i] = i[0] ? 32'haaaa5555 : 32'h5555aaaa;
            else begin
                state = advance(state);
                stream[i] = state[N-1:0];
            end
        end"""


def inventory(text):
    """Read the named, scalar connections emitted by OpenROAD write_verilog."""
    cells = {}
    for kind, inst, body in re.findall(rf"({PREFIX}\w+)\s+(\w+)\s*\(([^;]*)\);", text):
        pins = {}
        for connection in body.split(","):
            match = re.fullmatch(r"\s*\.(\w+)\(([^()]*)\)\s*", connection)
            if not match or match[1] in pins:
                raise ValueError(f"unexpected connection at {inst}: {connection}")
            pins[match[1]] = match[2].strip()
        cells[inst] = kind, pins
    if not cells or len(cells) != text.count(PREFIX):
        raise ValueError("unrecognized or duplicate standard-cell instances")
    return cells


def interface(top, cells, spec=None):
    if spec is None:
        inputs, width, output, count, _ = DESIGNS[top]
        bits = [f"{port}[{i}]" for port in inputs for i in range(width)]
        results = [f"{output}[{i}]" for i in range(count)] if count > 1 else [output]
    else:
        bits, results = custom.bits(spec["launch"]), custom.bits(spec["capture"])
        inputs = [name for name, _ in spec["launch"]]
        output = [name for name, _ in spec["capture"]]
    drivers, receivers, middles = {}, {}, []
    for inst, (kind, pins) in cells.items():
        if kind.startswith(PREFIX + "dfxtp_"):
            if pins["D"] in bits and pins["D"] not in drivers:
                drivers[pins["D"]] = inst
            elif pins["Q"] in results and pins["Q"] not in receivers:
                receivers[pins["Q"]] = inst
            elif top.endswith("_pipe") and pins["D"] not in bits and pins["Q"] not in results:
                middles.append(inst)
            else:
                raise ValueError(f"unexpected or duplicate register {inst}")
    if set(drivers) != set(bits) or set(receivers) != set(results):
        raise ValueError(f"{top}: incomplete launch or capture bank")
    info = dict(top=top, inputs=inputs, output=output, words=10000, middles=middles,
                check_launch_clocks=True,
                seed="0xffffffffffffffff" if top == "parity_wave" else "0xd1b54a32d192ed03",
                launches=[drivers[b] for b in bits], captures=[receivers[b] for b in results])
    if spec is not None:
        info.update(custom=spec, seed=None)
    return info


def checked_interface(folder, info):
    text = (folder / "routed.v").read_text()
    cells = inventory(text)
    if "custom" in info:
        if digest(folder / "routed.v") != info["sha256"]["routed.v"]:
            raise ValueError("routed.v differs from the gate export")
        custom.check_ports(info["top"], info["custom"], text)
    pins = interface(info["top"], cells, info.get("custom"))
    if "custom" in info and any(info[key] != value for key, value in pins.items()):
        raise ValueError("custom interface differs from the routed banks")
    return cells, pins


def builtin(info):
    top = info["top"]
    inputs, width, output, count, reference = DESIGNS[top]
    ports = [f".{port}(data[{i*width} +: {width}])" for i, port in enumerate(inputs)]
    ports.append(f".{output}(result)")
    full = "24'h000fff" if reference == HAMMING else "'1"
    arithmetic = ARITHMETIC.replace("FULL_SCALE", full)
    if reference == TILE:
        arithmetic = arithmetic.replace("32'haaaa5555", "64'haaaaaaaa55555555").replace(
            "32'h5555aaaa", "64'h55555555aaaaaaaa")
    stimulus = PARITY if top == "parity_wave" else arithmetic
    return dict(INPUT_BITS=len(info["launches"]), OUTPUT_BITS=count, PORTS=", ".join(ports),
                SEED=f"    localparam logic [63:0] Seed = 64'h{info['seed'][2:]};",
                STATE="logic [63:0] state;",
                FUNCTIONS=(HERE / "generators.sv.in").read_text().replace("@REFERENCE@", reference),
                STIMULUS=stimulus + "\n        for (int i = 0; i < Words; i++) answers[i] = reference(stream[i]);")


def bench(name, info, clock=None, setup=None, annotations=None, finish=""):
    values = custom.bench(name, info["custom"]) if "custom" in info else builtin(info)
    values.update(TOP=info["top"], CLOCK=CLOCK if clock is None else clock,
                  SETUP=SETUP if setup is None else setup,
                  ANNOTATIONS=ANNOTATIONS.replace("@TRIAL@", name) if annotations is None else annotations,
                  FINISH=finish)
    for key in ("launch", "capture"):
        for pin in ("CLK", "D", "Q"):
            instances = reversed(info["launches" if key == "launch" else "captures"])
            signals = ", ".join(f"dut.{inst}.{pin}" for inst in instances)
            values[f"{key.upper()}_{pin}"] = "{" + signals + "}"
    template = (HERE / "stream_tb.sv.in").read_text()
    return re.sub(r"@(\w+)@", lambda m: str(values[m[1]]), template)


def delays(raw, cells, captures, verilog):
    """Check the input pin and propagation path inventory before dropping timing checks."""
    model = dict(re.findall(r"module (\w+)\((.*?)endmodule", verilog, re.S))
    outputs = {"Q", "X", "Y", "HI"}
    drivers = {net: f"{inst}/{pin}" for inst, (_, pins) in cells.items()
               for pin, net in pins.items() if pin in outputs}
    wires = {(drivers.get(net, net), f"{inst}/{pin}") for inst, (_, pins) in cells.items()
             for pin, net in pins.items() if pin not in outputs}
    # Stop at Q. VCS can apply the output wire delay to the cell path itself.
    terminals = {(f"{inst}/Q", cells[inst][1]["Q"]) for inst in captures}
    nets = re.findall(r"\(INTERCONNECT (\S+) (\S+) ", raw)
    if Counter(nets) != Counter(wires | terminals):
        raise ValueError("SDF does not cover every routed driver and load pair exactly once")
    sdf = re.sub(r"    \(INTERCONNECT \S+/Q [^ /]+ .*\n", "", raw)
    sdf, checks = re.subn(r"  \(TIMINGCHECK\n.*?\n  \)\n", "", sdf, flags=re.S)
    sdf = sdf.replace("(IOPATH CLK Q ", "(IOPATH (posedge CLK) Q ")
    rising = sum(kind.startswith(PREFIX + "dfxtp_") for kind, _ in cells.values())
    flops = rising + sum(kind in {PREFIX + "dfrtn_1", PREFIX + "dlxtp_1"}
                         for kind, _ in cells.values())
    if (checks != flops or sdf.count("(IOPATH (posedge CLK) Q ") != rising or
            sdf.count("(INTERCONNECT ") != len(wires) or "(TIMINGCHECK" in sdf):
        raise ValueError("incorrect flop, timing check or wire coverage")
    instances = {}
    sections = re.findall(r"^ \(CELL\n(.*?^ \)\n)", sdf, re.M | re.S)
    if len(sections) != sdf.count(" (CELL\n"):
        raise ValueError("unrecognized SDF cell layout")
    for section in sections[1:]:
        match = re.search(r"\(INSTANCE (\w+)\)", section)
        if not match:
            raise ValueError("unrecognized SDF instance")
        inst = match[1]
        if inst in instances:
            raise ValueError(f"duplicate SDF instance {inst}")
        instances[inst] = section
    omitted = []
    for inst, (kind, pins) in cells.items():
        section = instances.pop(inst, "")
        arcs = Counter(re.findall(r"(?:if \(([^)]+)\) )?\((?:(?:pos|neg)edge )?(\w+) => \(?(\w+)",
                                  model[kind]))
        exported = Counter(re.findall(r"(?:\(COND ([^\n]+)\s+)?"
                                      r"\(IOPATH (?:\((?:pos|neg)edge )?(\w+)\)? (\w+)", section))
        if (arcs != exported or section.count("(COND ") != model[kind].count("if (")
                or (section and f'(CELLTYPE "{kind}")' not in section)):
            raise ValueError(f"{inst}: inconsistent cell type, conditions or arcs {arcs} vs {exported}")
        # At zero load, some FF inverter tables extrapolate below zero. Only
        # omit a dummy's output arc when write_verilog left that pin open.
        # Keep the clock sink, its wire delay and the extracted tree intact.
        if re.search(r"\(IOPATH .*[(:]-", section):
            if (not re.fullmatch(r"clkload\d+", inst) or set(pins) != {"A"}
                    or len(exported) != 1 or sum(exported.values()) != 1):
                raise ValueError(f"negative delay at connected or unsupported cell {inst}")
            _, _, pin = next(iter(exported))
            omitted.append(f"{inst}/{pin}")
            sdf = sdf.replace(" (CELL\n" + section, "", 1)
    if instances:
        raise ValueError(f"unmapped SDF instances {sorted(instances)}")
    counts = dict(cell_arcs=sdf.count("(IOPATH "), conditional_arcs=sdf.count("(COND "),
                  wires=len(wires), flops=flops)
    if omitted:
        counts["omitted_open_outputs"] = sorted(omitted)
    return sdf, counts


def export(route, out, corner, lib, cells, info):
    key = corner[:2]
    work = out / key
    work.mkdir(exist_ok=True)
    text, model = models.generate(lib, {kind for kind, _ in cells.values()})
    with TemporaryDirectory(dir=work) as tmp:
        tagged = Path(tmp) / lib.name
        tagged.write_text(text)
        run(["sta", "-no_init", "-exit", str(HERE / "export.tcl")], work, "sta.log",
            TOP=info["top"], LIB=str(tagged), NETLIST=str(route / "routed.v"),
            PARASITICS=str(route / "routed.spef"), INTERNAL="0")
    if "Warning:" in (work / "sta.log").read_text():
        raise ValueError(f"Inspect OpenSTA warnings in {work / 'sta.log'}")
    check_annotation(work / "parasitics.rpt")
    if (work / "paths.tsv").read_bytes() != (route / corner / "paths.tsv").read_bytes():
        raise ValueError(f"{key}: tagged library changed endpoint timing")
    sdf, coverage = delays((work / "raw.sdf").read_text(), cells, info["captures"], model)
    path = out / f"{key}.sdf"
    path.write_text(sdf)
    coverage["sdf_sha256"] = digest(path)
    coverage["raw_sdf_sha256"] = digest(work / "raw.sdf")
    info["annotation"][key] = coverage
    print(f"{path}: {coverage['cell_arcs']} cell arcs, {coverage['wires']} wires")
    return model


def probe(source, cells, pins):
    """Keep internal transitions separate from the receiver's D/C/E records."""
    monitors = ['    int probe_fd;',
                '    initial begin',
                '        wait (ready);',
                '        probe_fd = $fopen({prefix, "_probe.log"}, "w");',
                '        if (!probe_fd) $fatal(1, "Cannot open probe log");',
                '    end']
    for name in pins:
        inst, _, pin = name.partition("/")
        if inst not in cells or pin not in cells[inst][1]:
            raise ValueError(f"unknown probe {name}")
        signal = f"dut.{inst}.{pin}"
        monitors.append(f'    always @({signal}) if (probe_fd)\n'
                        f'        $fdisplay(probe_fd, "P %0d {name} %b", now_fs(), {signal});')
    return source.replace("endmodule", "\n".join(monitors) + "\nendmodule")


def directional_limits(out, info):
    """Compute the first integer ps above the worst pulse threshold plus uncertainty."""
    from inertial.quiet import report

    limits = {}
    for tag, coverage in info["annotation"].items():
        # The nominal threshold is independent of the period used to measure margin.
        diagnostic = report(out, tag, 10000, directional=True)
        branches = diagnostic["branches"]
        if not branches or "nominal_threshold_fs" not in branches[0]:
            raise ValueError(f"{tag}: no combinational gate-to-gate arc for the directional "
                             "pulse screen. Use a fixed-period test instead.")
        worst = branches[0]
        threshold = worst["nominal_threshold_fs"]
        uncertainty = diagnostic["uncertainty_ps"]
        floor = threshold // 1000 + uncertainty + 1
        limits[tag] = dict(threshold_fs=threshold, uncertainty_ps=uncertainty, min_period_ps=floor,
                           source=worst["source"], sink=worst["sink"],
                           sdf_sha256=coverage["sdf_sha256"])
        print(f"{tag}: pulse diagnostic floor {floor} ps at {worst['sink']}")
    return limits


def apply_table(route, name, table_path, sensor=None):
    """Select one fixed-period run per corner from this layout's measured clock table."""
    sys.path.insert(0, str(ROOT.parent / "wave-eda"))
    from calibration import autotune
    from launch import report as launch_margins

    out = ROOT / "build/gate" / name
    info = autotune.read(out / "manifest.json")
    table = autotune.read(table_path)
    if table["feasible"] is not True or table["errors"]:
        raise ValueError("clock selection did not pass at every corner")
    for source in ("gate_tb.sv", "routed.v", "cells.v", "timing.json"):
        if digest(out / source) != info["sha256"][source]:
            raise ValueError(f"{source} changed after preflight")
    settings = {key: table[key] for key in ("step_ps", "jitter_ps", "drift_ppm")}
    if "launch_aware" in table:
        settings["launch_aware"] = table["launch_aware"]
    if "ocv_ppm" in table:
        settings["ocv_ppm"] = table["ocv_ppm"]
    sensor = sensor or ROOT / "sensor/results.json"
    measured = autotune.generate(route, out, sensor, **settings)
    autotune.compare(table_path, measured)
    periods = {r["tag"]: r["period_ps"] for r in measured["entries"]}
    cases = [[corner[:2], periods[corner[:2]], 2] for corner in CORNERS]
    # A delayed launch tree can violate input hold before the datapath window closes.
    for tag, period, _ in cases:
        margins = launch_margins(out, tag, period, settings["jitter_ps"], settings["drift_ppm"])
        if not margins["passed"]:
            raise ValueError(f"{tag} at {period} ps: input setup or hold fails (see gate/launch.py)")
    (out / "cases.json").unlink(missing_ok=True)
    if table_path.resolve() != (out / "table.json").resolve():
        shutil.copyfile(table_path, out / "table.json")
    info["sha256"].update({file: digest(out / file) for file in ("directional.json", "table.json")})
    dump(out / "manifest.json", info)
    dump(out / "cases.json", cases)
    print(f"{out}: checking clock presets {cases}")


def prepare(route, name, cases, libdir, power=False, probes=(), preflight=False,
            manifest=None, vectors=None):
    route = route.resolve()
    summary = json.loads((route / "summary.json").read_text())
    top = summary["top"]
    if (manifest is None) != (vectors is None):
        raise ValueError("provide --manifest and --vectors together")
    if not summary["routed"] or (manifest is None and top not in DESIGNS):
        raise ValueError(f"unsupported routed trial {top}")
    netlist = (route / "routed.v").read_text()
    spec = None
    if manifest is not None:
        spec, packed = custom.read(top, manifest, vectors)
        custom.check_ports(top, spec, netlist)
    cells = inventory(netlist)
    info = interface(top, cells, spec)
    libs = {c: libdir / f"{PREFIX}{c}.lib" for c in CORNERS}
    files = [route / "routed.v", route / "routed.spef", *libs.values()]
    if "timing.json" in summary["sha256"]:
        files.append(route / "timing.json")
    for path in files:
        if digest(path) != summary["sha256"][path.name]:
            raise ValueError(f"{path} changed since screening")
    out = ROOT / "build/gate" / name
    out.mkdir(parents=True, exist_ok=spec is None)
    if spec is not None:
        (out / custom.FILE).write_bytes(packed)
    elif (out / custom.FILE).exists():
        raise ValueError("choose a fresh gate export name")
    (out / "cases.json").unlink(missing_ok=True)
    (out / "directional.json").unlink(missing_ok=True)
    (out / "table.json").unlink(missing_ok=True)
    info.update(route=os.path.relpath(route, ROOT), annotation={}, source_sha256=summary["sha256"])
    model = None
    for corner, lib in libs.items():
        generated = export(route, out, corner, lib, cells, info)
        if model is not None and model != generated:
            raise ValueError(f"cell functions or paths changed at {corner}")
        model = generated
    for filename in ("routed.v", "timing.json"):
        shutil.copyfile(route / filename, out / filename)
    (out / "cells.v").write_text(model)
    source = bench(name, info)
    if probes:
        source = probe(source, cells, probes)
        info["probes"] = probes
    if power:
        sys.path.insert(0, str(ROOT))
        from power.activity import instrument
        source = instrument(source, cells, info)
    (out / "gate_tb.sv").write_text(source)
    info["sha256"] = {p: digest(out / p) for p in ("routed.v", "cells.v", "gate_tb.sv", "timing.json")}
    if spec is not None:
        info["sha256"][custom.FILE] = digest(out / custom.FILE)
    dump(out / "manifest.json", info)
    if preflight:
        dump(out / "directional.json", directional_limits(out, info))
        info["sha256"]["directional.json"] = digest(out / "directional.json")
        dump(out / "manifest.json", info)
    else:
        dump(out / "cases.json", cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("route", type=Path, help="routed top directory containing summary.json")
    parser.add_argument("name", help="new directory under build/gate")
    parser.add_argument("cases", nargs="*", help="corner:period_ps:latency, e.g. tt:900:2")
    parser.add_argument("--preflight", action="store_true",
                        help="export all three SDFs and directional pulse floors before clock selection")
    parser.add_argument("--table", type=Path, help="set a preflight trial's cases from autotune.py")
    parser.add_argument("--manifest", type=Path, help="frontend port manifest for a custom wave block")
    parser.add_argument("--vectors", type=Path, help="port widths and 10,000 packed input/answer pairs")
    parser.add_argument("--sensor", type=Path, help="monitor characterization for --table (default: sensor/results.json)")
    parser.add_argument("--power", action="store_true", help="record switching activity for one case")
    parser.add_argument("--probe", action="append", default=[], metavar="INSTANCE/PIN",
                        help="also trace an internal scalar pin, repeat to trace more pins")
    args = parser.parse_args()
    if not args.table and not os.getenv("SKY130HD"):
        parser.error("set SKY130HD to the directory containing SKY130 HD Liberty files")
    if not re.fullmatch(r"[\w][\w.-]*", args.name) or args.name in ("tt", "ff", "ss"):
        parser.error("invalid or reserved trial name")
    cases = []
    for case in args.cases:
        m = re.fullmatch(r"(tt|ff|ss):([1-9]\d*):([12])", case)
        if not m or any(c[:2] == [m[1], int(m[2])] for c in cases):
            parser.error(f"invalid or repeated case {case}")
        cases.append([m[1], int(m[2]), int(m[3])])
    if args.power and len(cases) != 1:
        parser.error("--power requires exactly one case")
    if sum(map(bool, (cases, args.preflight, args.table))) != 1:
        parser.error("choose gate cases, --preflight or --table")
    if args.sensor and not args.table:
        parser.error("--sensor requires --table")
    if args.table and args.probe:
        parser.error("set --probe during preflight")
    if (args.manifest or args.vectors) and (args.table or args.power):
        parser.error("use --manifest and --vectors with --preflight or fixed cases without --power")
    try:
        if args.table:
            apply_table(args.route.resolve(), args.name, args.table, args.sensor)
        else:
            prepare(args.route, args.name, cases, Path(os.environ["SKY130HD"]).resolve(),
                    args.power, args.probe, args.preflight, args.manifest, args.vectors)
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
