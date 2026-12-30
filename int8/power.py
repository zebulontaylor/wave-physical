"""Measure two routed INT8 arrays at the same TT period and input rate.

Run from wave-physical with SKY130HD set. Prepare the SDFs and benches,
run the two printed CAE commands, then analyze the returned log directories.
"""
import argparse
import json
import math
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from gate import models, trial
from int8 import pulses
from power import activity, recount
from screen import check_annotation, digest, dump, run
from surfing.single_rail import generic_schedule, map as mapper

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
LENGTH = 16
MATRICES = 628
CYCLES = (MATRICES - 2) * LENGTH
LATENCY = 5
ACC_BITS = 32
SEED = 0x8C7D1253
VDD = 1.8
FILES = ("cells.v", "routed.v", "power_tb.sv", "vectors.hex", "power.sdf")
RELAY = """module pulse_relay(input D, E, FAST, output X);
    reg held;
    always @(posedge E or negedge FAST) held <= FAST ? D : 1'b0;
    assign X = held;
    specify
        (E => X) = (1, 1);
        (FAST => X) = (1, 1);
    endspecify
endmodule
"""


def vectors(acc_bits=ACC_BITS):
    """Pack a signed row-major dot product above each pair of input words."""
    state = SEED
    mask = (1 << acc_bits) - 1
    words = []
    for matrix in range(MATRICES):
        sums = [0] * 4
        for i in range(LENGTH):
            state ^= (state << 13) & 0xffffffff
            state ^= state >> 17
            state ^= (state << 5) & 0xffffffff
            # Exercise both signed extremes as well as independent random bytes.
            word = 0x807f7f80 if i == matrix % LENGTH else state
            a0, a1, b0, b1 = [(byte ^ 128) - 128 for byte in word.to_bytes(4, "little")]
            for r, a in enumerate((a0, a1)):
                for c, b in enumerate((b0, b1)):
                    sums[2*r+c] += a * b
            result = sum((value & mask) << (acc_bits*k) for k, value in enumerate(sums))
            # Four accumulators use one hex digit per bit of accumulator width.
            words.append(f"{result:0{acc_bits}x}{word:08x}")
    return words


def expected_results(words, latency):
    """Return one result line per last term, indexed by its output edge."""
    return [f"{i+latency} {words[i][:-8]}" for i in range(LENGTH-1, len(words), LENGTH)]


def inventory(path):
    text = path.read_text()
    cells = trial.inventory(text)
    for name, body in re.findall(r"pulse_relay\s+(\w+)\s*\(([^;]*)\);", text):
        pins = dict(re.findall(r"\.(\w+)\(([^()]*)\)", body))
        if name in cells or set(pins) != {"FAST", "E", "D", "X"}:
            raise ValueError(f"invalid relay {name}")
        cells[name] = mapper.RELAY, pins
    if text.count(mapper.RELAY) != sum(k == mapper.RELAY for k, _ in cells.values()):
        raise ValueError("incomplete relay inventory")
    return cells


def pulse_roots(plan):
    roots = {}
    for bank in range(2):
        for name, phase, width in (("fast", "phases_ps", "widths_ps"),
                                   ("eval", "eval_ps", "eval_width_ps")):
            start = plan[phase][bank] % plan["period_ps"]
            span = plan[width] if name == "eval" else plan[width][bank]
            if not 0 < span < plan["period_ps"]:
                raise ValueError(f"invalid {name}{bank} pulse")
            roots[f"{name}{bank}"] = start, span
    return roots


def probe_names(cells, roots):
    names = activity.pins(cells, {"launches": []})
    names.extend(("rst", "in_valid", "in_first", "in_last"))
    for port in ("a", "b", *roots):
        names.extend(f"{port}[{i}]" for i in range(4 if port in roots else 16))
    return names


def window_edge(latency):
    # For the 17-cycle array, start at the same edge as the 12-cycle array
    # so the entire window fits inside the uninterrupted input stream.
    return LENGTH - 1 + (12 if latency == 17 else latency)


def bench(name, period, cells, roots, latency=LATENCY, acc_bits=ACC_BITS):
    pulses = []
    for port, (start, width) in roots.items():
        pulses.append(f"""    logic [3:0] {port} = 0;
    initial begin
        #(period_ps + {start});
        forever begin
            {port} = '1;
            #{width};
            {port} = '0;
            #(period_ps - {width});
        end
    end""")
    names = probe_names(cells, roots)
    probes = "\n".join(f"    assign probes[{i}] = dut.{pin.replace('/', '.')};"
                       for i, pin in enumerate(names))
    report = "\n".join(f'        emit_pin({i}, "{pin}");' for i, pin in enumerate(names))
    block = Path(activity.__file__).with_name("activity.sv.in").read_text()
    # Observe 626 matrices' worth of activity with continuous input drives.
    block = re.sub(r"        // Start after.*?repeat \(3\) @\(posedge capture_clk\[0\]\);\n",
                   "", block, flags=re.S)
    block = block.replace("Words - 4", "Words - 2 * Length")
    block = block.replace("int toggles", "int rises [0:PinCount-1];\n    int toggles")
    block = block.replace("toggles[k]++;", "toggles[k]++;\n                if (probes[k]) rises[k]++;")
    block = block.replace("toggles[k] = 0;", "toggles[k] = 0;\n            rises[k] = 0;")
    block = block.replace('"%s %0d %0d", name, toggles[k], high_fs[k]',
                          '"%s %0d %0d %0d", name, toggles[k], high_fs[k], rises[k]')
    block = block.replace("@COUNT@", str(len(names))).replace("@TAPS@", probes)
    block = block.replace("@REPORT@", report)
    values = dict(PERIOD=period, LENGTH=LENGTH, MATRICES=MATRICES, TRIAL=name,
                  LATENCY=latency, SAMPLE="0.45" if latency == LATENCY else "0.90",
                  WINDOW_EDGE=window_edge(latency), RESULT_MSB=4*acc_bits-1, VECTOR_MSB=4*acc_bits+31,
                  PULSES="\n".join(pulses), PORTS="".join(f", .{p}" for p in roots),
                  ACTIVITY=block)
    return re.sub(r"@(\w+)@", lambda m: str(values[m[1]]),
                  (HERE / "power_tb.sv.in").read_text())


def sta(out, route, lib, period, mode):
    relay = ""
    if route.name == "surf":
        relay = str(out / "proxy.lib")
        proxy = pulses._proxy()
        if mode == "power":
            # The timing proxy has no supply. OpenSTA takes the switching
            # voltage from this library's default operating conditions.
            proxy = proxy.replace("library(pulse) {", f"""library(pulse) {{
    operating_conditions(tt) {{ voltage : {VDD}; temperature : 25; process : 1; }}
    default_operating_conditions : "tt";""")
        Path(relay).write_text(proxy)
    run(["sta", "-no_init", "-exit", str(HERE / "power.tcl")], out, "sta.log",
        LIB=str(lib), RELAY_LIB=relay, NETLIST=str(route / "routed.v"),
        PARASITICS=str(route / "routed.spef"), PERIOD_PS=str(period), MODE=mode)
    log = (out / "sta.log").read_text()
    if "Warning:" in log:
        raise ValueError(f"inspect {out / 'sta.log'}")
    check_annotation(out / "parasitics.rpt")
    return log.splitlines()[0]


def relay_rows(plan):
    return {row["name"]: (bank, row) for bank, stage in enumerate(plan["stages"])
            for row in stage["relays"]}


def relay_delays(sdf, plan):
    """Replace proxy delays with each loaded relay's TT 50% crossing times."""
    rows = relay_rows(plan)

    def replace(match):
        _, row = rows.pop(match[1])
        rise, fall, *_ = generic_schedule.relay_timing(row["x_load_ff"])
        section = match[0]
        for port, ps in (("E", rise), ("FAST", fall)):
            delay = ":".join([f"{ps / 1000:.6f}"] * 3)
            section, count = re.subn(rf"\(IOPATH {port} X [^\n]+",
                                     f"(IOPATH {port} X ({delay}) ({delay}))", section)
            if count != 1:
                raise ValueError(f"missing {match[1]}/{port} arc")
        return section

    sdf = re.sub(r'\(CELLTYPE "pulse_relay"\)\s+\(INSTANCE (\w+)\).*?^ \)\n',
                 replace, sdf, flags=re.M | re.S)
    if rows:
        raise ValueError("missing relay delay annotations")
    return sdf


def route_shape(route):
    timing = json.loads((route / "timing.json").read_text())
    latency = timing.get("latency", LATENCY)
    acc_bits = timing.get("acc_bits", ACC_BITS)
    if type(latency) is not int or not (0 < latency < LENGTH or latency == 17):
        raise ValueError(f"{route}: unsupported latency {latency}")
    if type(acc_bits) is not int or acc_bits not in (24, 32):
        raise ValueError(f"{route}: expected acc_bits of 24 or 32")
    return latency, acc_bits


def route_latency(route):
    return route_shape(route)[0]


def source_hashes(route, lib, period):
    sources = [lib, route / "routed.v", route / "routed.spef"]
    timing = json.loads((route / "timing.json").read_text())
    if (period < timing["static"]["min_period_ps"] or
            any(digest(p) != timing["sha256"][p.name] for p in sources)):
        raise ValueError(f"{route}: outside the static timing bounds or inputs changed")
    sources.append(route / "timing.json")
    if route.name == "surf":
        sources.extend([pulses.PROBE, route / "pulses.json"])
    return {p.name: digest(p) for p in sources}


def prepare(name, route, lib, plan):
    surf = route.name == "surf"
    latency, acc_bits = route_shape(route)
    out = ROOT / "build/gate" / name
    out.mkdir(parents=True)
    period = plan["period_ps"]
    roots = pulse_roots(plan) if surf else {}
    cells = inventory(route / "routed.v")
    kinds = {kind for kind, _ in cells.values()}
    relays = {inst for inst, (kind, _) in cells.items() if kind == mapper.RELAY}
    if relays != (relay_rows(plan).keys() if surf else set()):
        raise ValueError("pulse schedule does not cover routed relays")
    tagged, model = models.generate(lib, kinds - {mapper.RELAY})
    if surf:
        model += RELAY
    with TemporaryDirectory(dir=out) as temp:
        tagged_lib = Path(temp) / lib.name
        tagged_lib.write_text(tagged)
        version = sta(out, route, tagged_lib, period, "sdf")
    captures = [inst for inst, (_, pins) in cells.items()
                if pins.get("Q", "").startswith(("sums[", "out_valid"))]
    sdf, coverage = trial.delays((out / "raw.sdf").read_text(), cells, captures, model)
    if surf:
        sdf = relay_delays(sdf, plan)
    (out / "power.sdf").write_text(sdf)
    (out / "cells.v").write_text(model)
    shutil.copyfile(route / "routed.v", out / "routed.v")
    (out / "vectors.hex").write_text("\n".join(vectors(acc_bits)) + "\n")
    (out / "power_tb.sv").write_text(bench(name, period, cells, roots, latency, acc_bits))
    info = dict(variant=route.name, period_ps=period, latency=latency, acc_bits=acc_bits,
                opensta=version, annotation=coverage,
                source_sha256=source_hashes(route, lib, period),
                sha256={k: digest(out / k) for k in FILES})
    dump(out / "manifest.json", info)
    print(f"../wave-lab/scripts/cae.sh wave-int8-gate {name}")


def read_activity(logs, cells, roots, period, latency=LATENCY):
    header, *lines = (logs / "power.log").read_text().splitlines()
    duration = CYCLES * period * 1000
    # The first launch follows eight reset edges. The observation starts
    # 0.95 periods plus 1 fs after the trigger, following the next drive.
    first = window_edge(latency) + 1
    start = (8 + first) * period * 1000 + 950 * period + 1
    if header.split() != ["window_fs", str(start), str(start + duration)]:
        raise ValueError("incorrect activity window")
    measured, rises = {}, {}
    for line in lines:
        name, count, high, rising = line.split()
        count, high, rising = int(count), int(high), int(rising)
        if name in measured or count < 0 or not 0 <= high <= duration or abs(2*rising - count) > 1:
            raise ValueError(f"invalid activity at {name}")
        if name.endswith(("/CLK", "/E", "/FAST")) and count != 2 * CYCLES:
            raise ValueError(f"missing pulse edges at {name}")
        measured[name] = count, high / duration
        rises[name] = rising
    if measured.keys() != set(probe_names(cells, roots)) or measured["clk"] != (2*CYCLES, 0.5):
        raise ValueError("incomplete activity or incorrect clock duty")
    for port, (_, width) in roots.items():
        if any(measured[f"{port}[{i}]"] != (2*CYCLES, width / period) for i in range(4)):
            raise ValueError(f"incorrect {port} root pulses")
    if measured["rst"] != (0, 0) or measured["in_valid"] != (0, 1):
        raise ValueError("interrupted stream")
    for name in ("in_first", "in_last"):
        if measured[name] != (2 * CYCLES // LENGTH, 1 / LENGTH):
            raise ValueError(f"incorrect matrix boundaries at {name}")
    # The drives occur on falling edges. The first and final words occupy
    # 0.55 and 0.45 periods respectively, adjusted for the 1 fs offset.
    words = [int(w[-8:], 16) for w in vectors()[first:first+CYCLES+1]]
    for bit in range(32):
        name = f"{'a' if bit < 16 else 'b'}[{bit % 16}]"
        levels = [(word >> bit) & 1 for word in words]
        changes = sum(x != y for x, y in zip(levels, levels[1:]))
        high = (sum(levels[1:-1]) * period * 1000 + levels[0] * (550 * period - 1)
                + levels[-1] * (450 * period + 1))
        if measured[name] != (changes, high / duration):
            raise ValueError(f"{name}: input activity disagrees with the driven words")
    return measured, rises


def relay_energy(out, plan, measured, rises):
    """Apply the intrinsic and bias terms from generic_cost._energy in fJ."""
    caps = {k: float(v) * 1e15 for k, v in
            (line.split() for line in (out / "caps.tsv").read_text().splitlines())}
    intrinsic = 1.7 + 1.07 * (.65 + .9) / .65
    charge = bias = switching = 0.
    for name, (bank, row) in relay_rows(plan).items():
        pin = name + "/X"
        if not math.isclose(caps[pin], row["x_load_ff"], abs_tol=1e-5):
            raise ValueError(f"{pin}: capacitance differs from pulse schedule")
        rate = rises[pin] / CYCLES
        if not 0 <= rate <= 1:
            raise ValueError(f"{pin}: more than one pulse per period")
        wait = plan["eval_ps"][bank] - plan["phases_ps"][bank]
        duration = (1 - rate) * plan["widths_ps"][bank] + rate * wait
        charge += intrinsic * VDD**2 * rate
        bias += .038 * VDD * duration
        switching += caps[pin] * VDD**2 * measured[pin][0] / (2 * CYCLES)
    return dict(relay_intrinsic_pj=charge / 1000, relay_bias_pj=bias / 1000,
                relay_x_switching_pj=switching / 1000)


def subsets(out, cells, period):
    """Identify the extra cells used to separate successive products."""
    instances = {row[4]: float(row[3]) for row in
                 (line.split() for line in (out / "instances.rpt").read_text().splitlines()[3:])}
    parts = {}
    for label, pattern in (("pulse_buffers", r"pe\d+_pulse_buf_"),
                           ("midpoint_flops", r"pe\d+_l0_"),
                           ("delay_cells", r"pe\d+_gdelay_")):
        names = [name for name, (kind, _) in cells.items()
                 if re.match(pattern, name) and kind != mapper.RELAY]
        parts[label] = dict(count=len(names), pj_per_outer_product=period * sum(instances[n] for n in names))
    return parts


def estimate(logs, out, route, lib, plan):
    info = json.loads((logs / "manifest.json").read_text())
    period = plan["period_ps"]
    latency, acc_bits = route_shape(route)
    if (info["variant"] != route.name or info["period_ps"] != period or
            info.get("latency", LATENCY) != latency or
            info.get("acc_bits", ACC_BITS) != acc_bits or
            info["source_sha256"] != source_hashes(route, lib, period) or
            info["sha256"] != {name: digest(logs / name) for name in FILES}):
        raise ValueError(f"{logs}: staged files differ from the routed inputs")
    summary = (logs / "summary.log").read_text().splitlines()
    if (f"PASS power_tb period_ps={period} checked={MATRICES}" not in summary or
            "Regression exit code 0" not in summary or
            summary[-1] != "Log transfer exit code 0, validation exit code 0"):
        raise ValueError(f"{logs}: incomplete CAE regression")
    words = vectors(acc_bits)
    if (logs / "vectors.hex").read_text().splitlines() != words:
        raise ValueError(f"{logs}: incorrect input stream")
    if (logs / "results.log").read_text().lower().splitlines() != expected_results(words, latency):
        raise ValueError(f"{logs}: incorrect matrix results")
    cells = inventory(logs / "routed.v")
    surf = route.name == "surf"
    roots = pulse_roots(plan) if surf else {}
    measured, rises = read_activity(logs, cells, roots, period, latency)
    out.mkdir(parents=True)
    with (out / "activity.tcl").open("w") as fp:
        for name, (count, duty) in measured.items():
            if name == "clk":
                continue
            flag = "-pins" if "/" in name else "-input_ports"
            print(f"set_power_activity {flag} {{{name}}} -activity {count/CYCLES} -duty {duty}", file=fp)
    version = sta(out, route, lib, period, "power")
    annotated, missing = (out / "coverage.rpt").read_text().split("Unannotated pins:")
    outputs = {"out_valid"} | {f"sums[{i}]" for i in range(4*acc_bits)}
    if (set(re.findall(r"^\s*user (\S+)", annotated, re.M)) != measured.keys() - {"clk"}
            or set(missing.split()) != outputs | {"clk"}):
        raise ValueError(f"incomplete pin annotation in {out}")
    power = recount.power_summary(out, measured, CYCLES, period, VDD)
    power.pop("delay_cells")
    power.pop("delay_cells_w")
    terms = relay_energy(out, plan, measured, rises) if surf else {}
    # OpenSTA includes X net switching. Only the relay's intrinsic charge
    # and bias current are absent from Liberty.
    total = power.pop("pj_per_result") + terms.get("relay_intrinsic_pj", 0) + terms.get("relay_bias_pj", 0)
    return dict(logs=os.path.relpath(logs, ROOT), latency=latency, acc_bits=acc_bits,
                opensta=version, liberty=power,
                subsets=subsets(out, cells, period),
                **terms, pj_per_outer_product=total, pj_per_mac=total/4, pj_per_matrix=total*LENGTH,
                sha256={k: digest(logs / k) for k in ("manifest.json", "power.log", "results.log")})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=ROOT / "build/int8",
                        help="array build with route/{pipe,surf} and route/surf/pulses.json")
    sub = parser.add_subparsers(dest="command", required=True)
    export = sub.add_parser("prepare")
    export.add_argument("--name", help="gate trial prefix (default: build directory name plus _power)")
    export.add_argument("--variant", choices=["pipe", "surf"], help="export only the selected layout")
    analyze = sub.add_parser("analyze")
    analyze.add_argument("pipe", type=Path)
    analyze.add_argument("surf", type=Path)
    analyze.add_argument("--fast", type=Path, help="also measure the shorter schedule in fast/route/surf")
    analyze.add_argument("--target", type=Path, help="measure the 3.2 ns lane used for 1.6 ns interleaving")
    args = parser.parse_args()
    try:
        lib = Path(os.environ["SKY130HD"]).resolve() / mapper.TT
        build = args.build.resolve()
        routes = build / "route"
        plan = json.loads((routes / "surf/pulses.json").read_text())
        if plan["passed"] is not True or any(
                digest(path) != plan["sha256"][path.name]
                for path in (lib, pulses.PROBE, routes / "surf/routed.v", routes / "surf/routed.spef")):
            raise ValueError("expected a passing schedule for these routed inputs")
        if args.command == "prepare":
            name = args.name or f"{build.name}_power"
            if not re.fullmatch(r"[\w][\w.-]*", name):
                raise ValueError("invalid gate trial name")
            variants = [args.variant] if args.variant else ["pipe", "surf"]
            for variant in variants:
                prepare(f"{name}_{variant}", routes / variant, lib, plan)
        else:
            shape = route_shape(routes / "pipe")
            if (route_shape(routes / "surf") != shape or
                    args.fast and route_shape(build / "fast/route/surf") != shape):
                raise ValueError("expected the same latency and accumulator width for all layouts")
            latency, acc_bits = shape
            out = build / "power" / f"{args.pipe.name}_{args.surf.name}"
            pipe = estimate(args.pipe, out / "pipe", routes / "pipe", lib, plan)
            surf = estimate(args.surf, out / "surf", routes / "surf", lib, plan)
            delta = 100 * (surf["pj_per_mac"] / pipe["pj_per_mac"] - 1)
            dump(out / "energy.json", dict(period_ps=plan["period_ps"], voltage=VDD, seed=SEED,
                                          model=plan["model"], vectors_sha256=digest(args.pipe / "vectors.hex"),
                                          length=LENGTH, matrices_checked=MATRICES, cycles=CYCLES,
                                          latency=latency, acc_bits=acc_bits, macs_per_cycle=4, pipe=pipe, surf=surf,
                                          surf_change_pct=delta))
            print(f"{pipe['pj_per_mac']:.5f} -> {surf['pj_per_mac']:.5f} pJ/MAC ({delta:+.2f}%)")
            print(out / "energy.json")
            for label, name, logs in (("fast", "fast", args.fast), ("target", "paired", args.target)):
                if logs is None:
                    continue
                route = build / name / "route/surf"
                extra_plan = json.loads((route / "pulses.json").read_text())
                if route_shape(route) != shape or (label == "target" and extra_plan["period_ps"] != 3200):
                    raise ValueError(f"unexpected {label} operating point")
                result = estimate(logs, out / label, route, lib, extra_plan)
                dump(out / label / "energy.json", result)
                print(f"{extra_plan['period_ps']} ps: {result['pj_per_mac']:.5f} pJ/MAC")
    except (KeyError, ValueError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
