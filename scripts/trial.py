#!/usr/bin/env python3
"""Map, optionally balance, then route and time one isolated SKY130 trial."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from screen import CORNERS, DESIGNS, PREFIX, ROOT, digest, dump, run, screen, synthesize

sys.path.insert(0, str(ROOT.parent / "wave-eda"))
from timing.window import solve, unique_keys

sys.path.insert(0, str(ROOT))
from equiv.check import check, graph
import incremental


def read(path):
    return json.loads(path.read_text(), object_pairs_hook=unique_keys)


def loads(edit):
    """Return the load pins that share one noninverting delay segment."""
    also = edit.get("also", [])
    if not isinstance(also, list):
        raise ValueError("also must be a list of load pins")
    pins = [edit["sink"], *also]
    if not all(isinstance(pin, str) and "/" in pin for pin in pins):
        raise ValueError("expected instance/pin for every load")
    if len(set(pins)) != len(pins):
        raise ValueError(f"duplicate sink in {pins}")
    return pins


def apply_edits(netlist, plan, top, mapped_sha256):
    """Change individual load pins in the Yosys netlist. Preserve shared drivers."""
    if plan["top"] != top or plan["mapped_sha256"] != mapped_sha256:
        raise ValueError("plan does not match the original mapped.v")
    if not isinstance(plan["edits"], list) or not plan["edits"]:
        raise ValueError("expected at least one planned edit")
    modules = netlist["modules"]
    mod = modules[top]
    cells = mod["cells"]
    nets = mod["netnames"]
    primary = {bit for port in mod["ports"].values() if port["direction"] == "input"
               for bit in port["bits"]}
    bit = max(b for n in nets.values() for b in n["bits"] if isinstance(b, int))
    original = set(cells)
    resized = set()
    previous = {}
    for index, edit in enumerate(plan["edits"]):
        if "resize" in edit:
            name, new = edit["instance"], edit["resize"]
            if name not in original:
                raise ValueError(f"unknown original cell {name}")
            old = cells[name]["type"]
            if (name in resized or not old.startswith(PREFIX) or not re.fullmatch(
                    re.escape(old.rsplit("_", 1)[0]) + r"_\d+", new)
                    or new == old or new not in modules or "sink" in edit or "also" in edit):
                raise ValueError(f"invalid resize at {name}")
            cells[name]["type"] = new
            resized.add(name)
            continue
        location, kind, count = edit["sink"], edit["cell"], edit["count"]
        if (kind not in modules or not re.fullmatch(
                PREFIX + r"(buf|clkdlybuf4s\d+|dlygate4sd[123]|dlymetal6s[246]s)_\d+", kind)
                or type(count) is not int or count <= 0):
            raise ValueError(f"invalid delay chain at {location}")
        pins = loads(edit)
        segment = kind, frozenset(pins)
        wire = None
        for location in pins:
            name, pin = location.rsplit("/", 1)
            if name not in original or pin not in cells[name]["connections"]:
                raise ValueError(f"unknown original sink {location}")
            sink = cells[name]
            driver, = sink["connections"][pin]
            if (previous.get(location) == segment or sink["port_directions"][pin] != "input"
                    or pin == "CLK" or driver in primary or type(driver) is not int):
                raise ValueError(f"duplicate or invalid data sink {location}")
            if wire is not None and wire != driver:
                raise ValueError(f"load pins do not share a driver: {pins}")
            wire = driver
            previous[location] = segment
        for stage in range(count):
            inst = f"wp_delay_{index}_{stage}"
            net = inst + "_x"
            if inst in cells or net in nets:
                raise ValueError(f"delay name collision at {inst}")
            bit += 1
            cells[inst] = dict(hide_name=0, type=kind, parameters={}, attributes={},
                               port_directions={"A": "input", "X": "output"},
                               connections={"A": [wire], "X": [bit]})
            nets[net] = dict(hide_name=0, bits=[bit], attributes={})
            wire = bit
        for location in pins:
            name, pin = location.rsplit("/", 1)
            cells[name]["connections"][pin] = [wire]


def balance(folder, top, plan, lib):
    shutil.copyfile(plan, folder / "plan.json")
    (folder / "mapped.v").rename(folder / "base.v")
    (folder / "mapped.json").rename(folder / "base.json")
    netlist = read(folder / "base.json")
    apply_edits(netlist, read(folder / "plan.json"), top, digest(folder / "base.v"))
    dump(folder / "mapped.json", netlist)
    # Reading the mapped JSON keeps the exact gates and instance names. ABC
    # would optimize away the logically transparent chains if run again.
    (folder / "edit.ys").write_text(f"""read_json mapped.json
hierarchy -check -top {top}
check -assert
write_verilog -noattr -noexpr mapped.v
tee -o stats.json stat -json -liberty "{lib}"
""")
    run(["yosys", "edit.ys"], folder, "edit.log")


def fingerprints(paths):
    hashes = {}
    for path in paths:
        if path.name in hashes:
            raise ValueError(f"ambiguous input basename {path.name}")
        hashes[path.name] = digest(path)
    return hashes


def verify_hashes(paths, hashes):
    for path in paths:
        if digest(path) != hashes[path.name]:
            raise ValueError(f"{path} changed. Start a fresh trial.")


def prepare_seed(args, build, counts, inputs):
    """Validate the original mapping and the physical inputs before loading OpenDB."""
    top = args.top
    seed = args.seed_trial.resolve(strict=True)
    if seed.name == top and seed.parent.name == "route":
        seed = seed.parent.parent
    route = seed / "route" / top
    folder = seed / top
    manifest = read(route / "trial.json")
    if (manifest["top"] != top or manifest["bits"] != list(counts)
            or manifest["core_um"] != args.core_um
            or manifest.get("launch_clock_stages", 0) != args.launch_clock_stages
            or manifest.get("capture_clock_stages", 0) != getattr(args, "capture_clock_stages", 0)
            or manifest.get("capture_clock_drive", 1) != 1):
        raise ValueError("seed trial has a different top, register inventory, floorplan or clock plan")
    hashes = manifest["sha256"]
    files = [*inputs, folder / "mapped.v", folder / "mapped.json", route / "routed.v",
             route / "routed.spef", route / "timing.json", route / "equivalence.json"]
    if "base.v" in hashes:
        files += [folder / "base.v", folder / "plan.json"]
    files += [route / name for name in ("routed.odb", "routed.def") if name in hashes]
    verify_hashes(files, hashes)
    target = build / top
    original = "base.v" if "base.v" in hashes else "mapped.v"
    if hashes[original] != digest(target / "base.v"):
        raise ValueError("seed trial has a different original mapping")
    before = read(folder / "mapped.json")["modules"][top]
    after = read(target / "mapped.json")["modules"][top]
    destination = build / "route" / top
    destination.mkdir(parents=True, exist_ok=False)
    incremental.write_edits(destination / "seed.edits", before, after, read(target / "plan.json"))
    return dict(seed=str(seed), seed_trial_sha256=digest(route / "trial.json"),
                seed_odb_sha256=hashes.get("routed.odb") or digest(route / "routed.odb"))


def windows(timing, summary, cycles):
    if (set(summary["corners"]) != set(CORNERS)
            or [c["name"] for c in timing["corners"]] != list(CORNERS)):
        raise ValueError("incomplete timing corner set")
    limits = {}
    for name in CORNERS:
        pulse = summary["corners"][name]["pulse"]["min_period_ps"]
        if type(pulse) is not int or pulse <= 0:
            raise ValueError(f"invalid pulse width floor for {name}")
    for corner in (*CORNERS, "all"):
        data = dict(timing, corners=[c for c in timing["corners"]
                                    if corner == "all" or c["name"] == corner])
        pulse = max(summary["corners"][c["name"]]["pulse"]["min_period_ps"]
                    for c in data["corners"])
        result = solve(data, cycles)
        lower = max(pulse, result["min_period_ps"])
        upper = result["max_period_ps"]
        feasible = result["window_feasible"] and (upper is None or lower <= upper)
        limits[corner] = dict(min_period_ps=lower, max_period_ps=upper, feasible=feasible,
                              pulse_floor_ps=pulse, data_floor_ps=result["min_period_ps"])
    return limits


def verify_capture_clocks(mapped, routed, stages, drive=1):
    """Require the ordered delay chain on all output registers and no input register."""
    types, paths = graph(routed)
    _, original = graph(mapped)
    chain = [f"wp_capture_delay_{i}" for i in range(stages)]
    if ({name for name in types if name.startswith("wp_capture_delay_")} != set(chain)
            or any(types[name] != PREFIX + f"clkbuf_{drive}" for name in chain)):
        raise ValueError("unexpected capture clock buffer inventory")
    for pin, source in original.items():
        if not pin.endswith("/CLK"):
            continue
        inst = pin.rsplit("/", 1)[0]
        launch = original[inst + "/D"].startswith("@")
        driver, seen, delay = paths[pin], set(), []
        while not driver.startswith("@"):
            owner, port = driver.rsplit("/", 1)
            if owner in seen or port != "X" or not types[owner].startswith(PREFIX + "clkbuf_"):
                raise ValueError(f"invalid capture clock path to {pin}")
            seen.add(owner)
            if owner in chain:
                delay.append(owner)
            driver = paths[owner + "/A"]
        if source != driver or delay[::-1] != ([] if launch else chain):
            raise ValueError(f"wrong capture clock stages at {pin}")


def finalize(build, top, sources, libs, core_um, counts, launch_stages=0, *,
             wave_cycles=2, pipeline_cycles=None, capture_stages=0, refit_capture=False,
             reuse=None):
    """Check the physical result and publish its manifest only after both proofs."""
    folder = build / top
    routed = build / "route" / top
    summary = read(routed / "summary.json")
    mapped = read(folder / "summary.json")
    plan = folder / "plan.json"
    netlist = folder / "mapped.v"
    verify_hashes([*sources, *libs.values(), netlist], mapped["sha256"])
    verify_hashes([*libs.values(), netlist, routed / "routed.v", routed / "routed.spef",
                   routed / "timing.json"], summary["sha256"])
    for corner in CORNERS:
        row = summary["corners"][corner]
        if row["slew_or_cap_violations"]:
            raise ValueError(f"electrical violations in {routed / corner / 'limits.rpt'}")
        if row["pulse"]["checks"] != 2 * summary["flops"]:
            raise ValueError(f"incomplete pulse checks at {corner}")
    log = (routed / "openroad.log").read_text()
    area = re.findall(r"^Design area ([0-9.]+) um\^2", log, re.MULTILINE)
    if len(area) != 1 or f"ROUTE top={top} routed=1 drc=0 antenna=0" not in log:
        raise ValueError("missing clean routing result or pre-filler area")
    timing = read(routed / "timing.json")
    # Each conventional register path still has one cycle at any pipeline depth.
    limits = windows(timing, summary, wave_cycles if top.endswith("_wave") else 1)
    stats = read(folder / "stats.json")["modules"]["\\" + top]
    design = read(folder / "mapped.json")
    tools = dict(yosys=design["creator"],
                 openroad=log.splitlines()[0].strip(),
                 sta=(routed / CORNERS[0] / "sta.log").read_text().split(" Copyright")[0])
    cells = (routed / "routed.v").read_text()
    clock_stages = re.findall(r"\bwp_launch_delay_(\d+)\s*\(", cells)
    if sorted(map(int, clock_stages)) != list(range(launch_stages)):
        raise ValueError("routed launch delay chain differs from the requested length")
    files = [*sources, folder / "mapped.json", folder / "stats.json", routed / "openroad.log",
             routed / "summary.json"]
    files.append(routed / "route.tcl")
    files.extend((routed / "routed.odb", routed / "routed.def"))
    if reuse:
        files.extend(routed / name for name in ("incremental.tcl", "seed.edits", "seed.v", "seed.def"))
    if (folder / "tile_map.json").exists():
        files.append(folder / "tile_map.json")
    if plan.exists():
        files.extend((plan, folder / "base.v", folder / "base.json"))
        proof = check(top, folder / "base.v", netlist, libs[CORNERS[0]], plan)
        dump(folder / "equivalence.json", proof)
    proof = check(top, netlist, routed / "routed.v", libs[CORNERS[0]], routed=True,
                  launch_clock_stages=launch_stages)
    if capture_stages:
        (routed / "clock_check.ys").write_text(f"""read_liberty -lib -ignore_miss_func "{libs[CORNERS[0]]}"
read_verilog -noautowire routed.v
hierarchy -check -top {top}
check -assert
write_json clock_check.json
""")
        run(["yosys", "clock_check.ys"], routed, "clock_check.log")
        verify_capture_clocks(design["modules"][top], read(routed / "clock_check.json")["modules"][top],
                              capture_stages, 8 if refit_capture else 1)
        proof["capture_clock_stages"] = capture_stages
        if refit_capture:
            proof["capture_clock_drive"] = 8
            files.extend((folder / "seed.tsv", routed / "refit.json"))
    dump(routed / "equivalence.json", proof)
    files.append(routed / "equivalence.json")
    delays = Counter(c["type"] for n, c in design["modules"][top]["cells"].items()
                     if re.fullmatch(r"wp_delay_\d+_\d+", n))
    delay_area = sum(float(design["modules"][kind]["attributes"]["area"]) * count
                     for kind, count in delays.items())
    manifest = dict(top=top, source=sources[0].name, tools=tools, core_um=core_um,
                    die_um=core_um + 20, bits=counts, or_seed=-1, threads=4,
                    area_um2=float(area[0]), mapped_area_um2=stats["area"],
                    mapped_sequential_um2=stats["sequential_area"],
                    clock_sinks=summary["flops"],
                    launch_clock_stages=launch_stages,
                    clock_buffers=len(re.findall(r"\bclkbuf_\w+\s*\(", cells)),
                    clock_dummy_loads=len(re.findall(r"\bclkload\d+\s*\(", cells)),
                    delay_cells=sum(delays.values()), delay_cell_counts=dict(delays),
                    delay_area_um2=round(delay_area, 6),
                    sha256={**summary["sha256"], **fingerprints(files)}, windows=limits)
    if reuse:
        manifest["reuse"] = incremental.measure(routed, reuse)
    if top.endswith("_wave") and wave_cycles != 2:
        manifest["wave_cycles"] = wave_cycles
    if pipeline_cycles is not None:
        if not top.endswith("_pipe") or type(pipeline_cycles) is not int or pipeline_cycles < 2:
            raise ValueError("invalid registered pipeline depth")
        manifest["pipeline_cycles"] = pipeline_cycles
    if capture_stages:
        manifest["capture_clock_stages"] = capture_stages
        if refit_capture:
            manifest["capture_clock_drive"] = 8
    if launch_stages or capture_stages:
        manifest["clock"] = {c: summary["corners"][c]["clock"] for c in CORNERS}
        for corner in CORNERS:
            manifest["sha256"][corner + "/clock.tsv"] = digest(routed / corner / "clock.tsv")
    # Consumers watch for trial.json before opening the completed build.
    pending = routed / "trial.json.tmp"
    dump(pending, manifest)
    pending.replace(routed / "trial.json")
    for c, row in limits.items():
        high = row["max_period_ps"] if row["max_period_ps"] is not None else "unbounded"
        print(f"{c}: {row['min_period_ps']}..{high} ps "
              f"({'open' if row['feasible'] else 'empty'})")
    print(routed / "trial.json")


def trial(args):
    top = args.top
    seed = getattr(args, "seed_trial", None)
    if seed and not args.plan:
        raise ValueError("--seed-trial requires a complete replacement --plan")
    design, variant = top.rsplit("_", 1)
    if args.rtl:
        source = args.rtl.resolve(strict=True)
        counts = tuple(args.bits)
    else:
        repo, launch, output, middle = DESIGNS[design]
        source = ROOT.parent / repo / "rtl" / (design + ".sv")
        counts = (launch, output, middle if variant == "pipe" else 0)
    build = ROOT / "build" / "trials" / args.name
    folder = build / top
    folder.mkdir(parents=True, exist_ok=False)
    pdk = Path(os.environ["SKY130HD"]).resolve()
    libs = {c: pdk / (PREFIX + c + ".lib") for c in CORNERS}
    tt = libs[CORNERS[0]]
    extras = [path.resolve(strict=True) for path in args.extra_rtl]
    sources = [source, *extras]
    inputs = [*sources, *libs.values()]
    original = fingerprints(inputs)
    if args.tile_map:
        from tile_map import synthesize_tile
        synthesize_tile(folder, top, args.tile_map.resolve(), tt, midpoint_bits=counts[2])
        proof = read(folder / "tile_map.json")["rtl_equivalence"]
        if proof["rtl_sha256"] != fingerprints(sources) or not proof["equivalent"]:
            raise ValueError("tile proof and trial RTL differ")
    else:
        synthesize(folder, top, source, tt, extras)
    if args.plan:
        balance(folder, top, args.plan, tt)
    artifacts = [folder / filename for filename in ("mapped.v", "mapped.json", "stats.json")]
    if args.tile_map:
        artifacts.append(folder / "tile_map.json")
    if args.plan:
        artifacts += [folder / f for f in ("base.v", "base.json", "plan.json")]
    expected = fingerprints(artifacts)
    args.routed = False
    screen(args, design, variant, libs, build=build, source=source,
           expected_counts=counts, remap=False, extra_rtl=extras)
    seed_odb = ""
    reuse = None
    if seed:
        reuse = prepare_seed(args, build, counts, inputs)
        seed_odb = str(Path(reuse["seed"]) / "route" / top / "routed.odb")
    subprocess.run([ROOT / "route/run.sh", "--top", top], check=True,
                   env={**os.environ, "WAVE_BUILD_DIR": str(build),
                        "WAVE_SEED_ODB": seed_odb,
                        "WAVE_CLOCK_PORT": "clk",
                        "WAVE_LAUNCH_STAGES": str(args.launch_clock_stages),
                        "WAVE_CAPTURE_STAGES": str(getattr(args, "capture_clock_stages", 0)),
                        "WAVE_CORE_UM": str(args.core_um)})
    args.routed = True
    screen(args, design, variant, libs, build=build, source=source,
           expected_counts=counts, remap=False, extra_rtl=extras)
    verify_hashes(inputs, original)
    verify_hashes(artifacts, expected)
    finalize(build, top, sources, libs, args.core_um, counts, args.launch_clock_stages,
             wave_cycles=getattr(args, "wave_cycles", None) or 2,
             capture_stages=getattr(args, "capture_clock_stages", 0), reuse=reuse)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", required=True, help="new trial under build/trials/")
    parser.add_argument("--top", required=True, help="module ending in _pipe or _wave")
    parser.add_argument("--rtl", type=Path, help="source for a custom top, requires --bits")
    parser.add_argument("--extra-rtl", nargs="+", type=Path, default=[],
                        help="supporting files read before the top")
    parser.add_argument("--core-um", type=int, default=130, help="square core width (default 130)")
    parser.add_argument("--wave-cycles", type=int,
                        help="capture edge index for a wave trial's period windows (default 2)")
    parser.add_argument("--bits", nargs=3, type=int, metavar=("LAUNCH", "OUTPUT", "MIDDLE"))
    parser.add_argument("--plan", type=Path, help="JSON edits bound to the mapped netlist hash")
    parser.add_argument("--seed-trial", type=Path,
                        help="reuse a completed trial's placement, clocks and routing with a replacement plan")
    parser.add_argument("--tile-map", type=Path,
                        help="replicate a mapped dot4csa_wave or dot4compact_wave directory")
    parser.add_argument("--launch-clock-stages", type=int, default=0,
                        help="extra clkbuf_1 stages on the launch bank before CTS")
    parser.add_argument("--capture-clock-stages", type=int, default=0,
                        help="extra clkbuf_1 stages on the capture bank before CTS")
    parser.add_argument("--guard-ps", type=int, default=20, help="internal stability guard (default 20)")
    parser.add_argument("--uncertainty-ps", type=int, default=20, help="per-check margin (default 20)")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.name):
        parser.error("use letters, numbers, underscores or hyphens for --name")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*_(wave|pipe)", args.top):
        parser.error("expected a top ending in _wave or _pipe")
    if bool(args.rtl) != bool(args.bits) or (not args.rtl and args.top.rsplit("_", 1)[0] not in DESIGNS):
        parser.error("provide both --rtl and --bits for a custom top")
    if args.guard_ps < 0 or args.uncertainty_ps < 0:
        parser.error("guard and uncertainty must be nonnegative")
    if args.core_um <= 0:
        parser.error("core width must be positive")
    if args.wave_cycles is not None and (args.wave_cycles < 1 or not args.top.endswith("_wave")):
        parser.error("--wave-cycles requires a wave top and positive capture edge")
    if args.tile_map and args.top not in ("tiledcsa_wave", "tiledcompact_wave", "tiledcompact_pipe"):
        parser.error("--tile-map requires tiledcsa_wave, tiledcompact_wave or tiledcompact_pipe")
    if args.launch_clock_stages < 0 or (args.launch_clock_stages and not args.top.endswith("_wave")):
        parser.error("launch clock stages must be nonnegative and apply only to a wave design")
    if args.capture_clock_stages < 0 or (args.capture_clock_stages and
                                        (args.launch_clock_stages or not args.top.endswith("_wave"))):
        parser.error("capture clock stages require a wave design and no launch delay stages")
    if args.bits:
        launch, output, middle = args.bits
        if min(launch, output) <= 0 or middle < 0:
            parser.error("expected positive launch and output widths and a nonnegative midpoint")
        if args.top.endswith("_wave") != (middle == 0):
            parser.error("only a _pipe top has midpoint registers")
    try:
        trial(args)
    except (OSError, KeyError, ValueError, TypeError, subprocess.CalledProcessError) as e:
        parser.error(str(e))


if __name__ == "__main__":
    main()
