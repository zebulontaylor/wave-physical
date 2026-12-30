"""Run short matched launch sequences on transistor copies of routed HD tiles."""

import argparse
from collections import Counter
import json
from math import isfinite
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from surfing.reference import hd, check_cells
from surfing.reference.measure import measure
from surfing.tile import run
from patterns import analog

ARCHIVE = ROOT.parent / "wave-lab/reports/calibration/results.json"
TRIALS = {"compact_cut15": "tiledcompact_pipe", "tile_cm3100": "tiledcompact_wave"}
PERIOD = {"compact_cut15": dict(tt=3000, ff=1900, ss=12800),
          "tile_cm3100": dict(tt=3200, ff=2100, ss=12400)}
STEPS = dict(tt=15, ff=10, ss=55)
POWER = dict(VGND="0", VNB="0", VPB="vdd", VPWR="vdd")
ARITHMETIC = {"a22oi_1", "and2_1", "nand2_1", "nor2_1", "o22ai_1", "xnor2_1", "xor2_1"}


def read_route(trial, ports):
    folder = ROOT / "build/trials" / trial / "route" / TRIALS[trial]
    archive = json.loads(ARCHIVE.read_text())
    report = archive[trial] if trial == "compact_cut15" else archive["layouts"][trial]
    netlist, spef = folder / "routed.v", folder / "routed.spef"
    hashes = {p.name: hd.digest(p) for p in (netlist, spef)}
    if any(report["sha256"][n] != h for n, h in hashes.items()):
        raise ValueError("route differs from calibration archive")
    design = netlist.read_text()
    text = spef.read_text()
    if '*C_UNIT 1 PF' not in text or '"PIN_CAP NONE"' not in text:
        raise ValueError("expected SPEF in pF excluding pin capacitances")
    mapping = dict(re.findall(r"^\*(\d+) (\S+)$", text, re.M))
    caps = {mapping[n]: float(c) for n, c in re.findall(r"^\*D_NET \*(\d+) (\S+)$", text, re.M)}
    cells, nets = {}, set()
    for kind, name, body in re.findall(hd.PREFIX + r"(\w+) (\w+) \(([^;]*)\);", design):
        pins = dict(re.findall(r"\.(\w+)\((\S+?)\)", body))
        nets.update(pins.values())
        if name.startswith("clkload") and pins.keys() == {"A"}:
            output, = set(ports[kind]) - POWER.keys() - {"A"}
            pins[output] = f"open_{name}"
        if name in cells or set(ports[kind]) != pins.keys() | POWER.keys():
            raise ValueError(f"unexpected instance or pins for {name}")
        cells[name] = kind, pins
    counts = Counter(t for t, _ in cells.values())
    geometry = json.loads((hd.HERE.parent / "area/hd.json").read_text())
    if (counts != geometry["references"][trial]["counts"] or nets != caps.keys()
            or len(cells) != design.count(hd.PREFIX)):
        raise ValueError(f"incomplete route for {trial}")
    return cells, caps, hashes


def signal(net):
    match = re.fullmatch(r"(rows|cols|sums)\[(\d+)\]", net)
    if not match:
        return net.lower()
    port, i = match.groups()
    if port == "sums":
        return "q" + i
    return "d" + str(int(i) + (32 if port == "cols" else 0))


def split_commands(path, cells):
    """Use the pulse experiment's threshold convention for each arithmetic row."""
    text = path.read_text()
    nfets = {}
    for kind in sorted(ARITHMETIC):
        block, = re.findall(rf"^\.subckt {kind} .*?^\.ends$", text, re.M | re.S)
        nfets[kind] = re.findall(r"^(M\d+) .*sky130_fd_pr__nfet_01v8__model ", block, re.M)
        if not nfets[kind]:
            raise ValueError(f"no NMOS in {kind}")
    stress = [dict(delta_mv=delta, cells=0, nfets=0) for delta in (25, -25)]
    commands = []
    for name, (kind, _) in cells.items():
        if kind in ARITHMETIC:
            row = int(re.fullmatch(r"d([01])[01]_\d+_", name)[1])
            stress[row]["cells"] += 1
            for device in nfets[kind]:
                key = f"@m.x{name}.{device.lower()}[delvto]"
                shift = stress[row]["delta_mv"] / 1000
                commands.extend([f"alter {key} = {shift}", f"print {key}"])
                stress[row]["nfets"] += 1
    return stress, commands


def deck(trial, corner, dest, period=None, step=None, split=False, operating_point=None,
         cellrc=False):
    ports = check_cells.stage(dest, corner, cellrc)
    cells, caps, hashes = read_route(trial, ports)
    vdd, temp = operating_point or run.CORNERS[corner][:2]
    period = period or PERIOD[trial][corner]
    step = step or STEPS[corner]
    burst = analog("tile")
    words = burst + [burst[-1]]
    # Keep launching the last operand through two more rising edges to drain.
    times = [200 + period*i for i in range(len(words)+2)]
    stop = times[-1]+period
    lines = check_cells.preamble(corner, operating_point) + run.stimuli(
        range(64), words + [words[-1]]*2, times, period, vdd)
    flops = {}
    extra, commands = {}, []
    if cellrc:
        extra["cellrc_sha256"] = {p.name: hd.digest(p) for p in check_cells.CELLRC}
    if split:
        extra["row_stress"], commands = split_commands(dest / "hd.spice", cells)
    for name, (kind, pins) in cells.items():
        nodes = {p: signal(n) for p, n in pins.items()} | POWER
        args = " ".join(nodes[p] for p in ports[kind])
        lines.append(f"X{name} {args} {kind}")
        if kind.startswith("dfxtp_"):
            flops[name] = {p: nodes[p] for p in ("D", "Q", "CLK")}
    for i, (net, cap) in enumerate(sorted(caps.items())):
        if cap > 0:
            lines.append(f"Cwire{i} {signal(net)} 0 {cap}p")
    for i in range(40):
        lines.append(f"Cout{i} q{i} 0 6f")
    saves = sorted({"clk", *(n for f in flops.values() for n in f.values())})
    for i in range(0, len(saves), 24):
        lines.append(".save " + " ".join(f"v({n})" for n in saves[i:i+24]))
    lines += [".save i(vdd)", ".control", "set num_threads=1", *commands,
              f"tran {step}p {stop}p 0 {step}p", "write trace.raw all",
              "rusage all", "quit", ".endc", ".end", ""]
    return dict(trial=trial, corner=corner, supply_v=vdd, temperature_c=temp, words=words,
                period_ps=period, step_ps=step, stop_ps=stop, rises_ps=times, flops=flops,
                route_sha256=hashes, nets=len(caps), wire_pf=round(sum(caps.values()), 6),
                instances=len(cells), deck="\n".join(lines), **extra)


def characterize(trial, corner, period=None, step=None, reuse=False, split=False,
                 supply_v=None, temperature_c=None, cellrc=False):
    vdd, temp = run.CORNERS[corner][:2]
    vdd = vdd if supply_v is None else supply_v
    temp = temp if temperature_c is None else temperature_c
    if not isfinite(vdd) or vdd <= 0:
        raise ValueError("supply must be positive and finite")
    operating_point = (vdd, temp)
    label = corner
    if operating_point != run.CORNERS[corner][:2]:
        label += f"_{vdd:g}V_{temp}C"
    if cellrc:
        label += "_cellrc"
    suffix = "_split" if split else ""
    dest = hd.BUILD / f"{trial}_{label}_{period or PERIOD[trial][corner]}_{step or STEPS[corner]}{suffix}"
    cells = hd.BUILD / f"cells_{label}"
    counts = check_cells.check(corner, dest=cells, operating_point=operating_point, cellrc=cellrc,
                               reuse=reuse or (cells / "trace.raw").is_file())
    if reuse:
        with TemporaryDirectory() as tmp:
            d = deck(trial, corner, Path(tmp), period, step, split, operating_point, cellrc)
            for name in ("models.spice", "hd.spice"):
                if hd.digest(Path(tmp)/name) != hd.digest(dest/name):
                    raise ValueError(f"changed {name}")
            if ((dest / "run.sp").read_text() != d.pop("deck")
                    or json.loads((dest / "schedule.json").read_text()) != d):
                raise ValueError(f"changed stimulus or tile in {dest}")
    else:
        dest.mkdir(exist_ok=False)
        d = deck(trial, corner, dest, period, step, split, operating_point, cellrc)
        (dest / "run.sp").write_text(d.pop("deck"))
        (dest / "schedule.json").write_text(json.dumps(d, indent=2)+"\n")
        print(f"Starting {dest}", flush=True)
        run.simulate(dest)
    result = measure(dest)
    result["cell_checks"] = counts
    result["source_sha256"] = source_hashes()
    report = dest / "results.json"
    report.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n")
    print(f"{len(result['errors'])} sample mismatches in {sum(result['checks'].values())} checks, "
          f"{len(result['q_event_errors'])} Q transition mismatches. {report}")
    return result


def source_hashes():
    sources = [hd.HERE / name for name in ("models.sha256", "hd.py", "reference.py",
                                          "check_cells.py", "measure.py")]
    sources.extend(hd.HERE.parent / name for name in ("models.sha256", "tile/shared.py",
                                                      "tile/trace.py", "area/hd.json"))
    return {str(p.relative_to(hd.HERE.parent)): hd.digest(p) for p in sources}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trial", choices=TRIALS, default="compact_cut15")
    parser.add_argument("--corner", choices=run.CORNERS, default="tt")
    parser.add_argument("--supply-v", type=float, help="override the process corner's supply")
    parser.add_argument("--temperature-c", type=int, help="override the process corner's temperature")
    parser.add_argument("--period", type=int, help="clock period in ps")
    parser.add_argument("--step", type=int, help="maximum timestep in ps")
    parser.add_argument("--reuse", action="store_true", help="check the existing raw trace")
    parser.add_argument("--cellrc", action="store_true",
                        help="include Magic-extracted HD cell junctions and internal capacitance")
    parser.add_argument("--split", action="store_true", help="shift arithmetic NMOS thresholds by row")
    args = parser.parse_args()
    if (args.period is not None and args.period <= 0) or (args.step is not None and args.step <= 0):
        parser.error("period and step must be positive")
    result = characterize(**vars(args))
    return int(bool(result["errors"] or result["q_event_errors"]))


if __name__ == "__main__":
    sys.exit(main())
