"""Route a single-rail design and check the coupled SPEF against its pins."""

import argparse
from collections import Counter, defaultdict
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from surfing.wires.report import digest, extract


ROOT = Path(__file__).resolve().parents[2]
PULSE = Path(__file__).resolve().parent / "pulse_cell" / "pulse_relay"
OPENROAD = ROOT.parents[1] / "AccumulatorEvaluation/OpenROAD"
YAML = ROOT.parents[1] / "SiliconBadgers-rtl-ppa/build/ppa/yaml-build"
PLATFORM = (
    "sky130hd.vars", "sky130hd.tlef", "sky130hd_std_cell.lef",
    "sky130hd.tracks", "sky130hd.pdn.tcl", "sky130hd.rcx_rules",
    "sky130_fd_sc_hd__tt_025C_1v80.lib",
)


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def audit(folder):
    design = json.loads((folder / "design.json").read_text())
    cells = {cell["name"]: cell for cell in design["cells"]}
    expected = {}
    for cell in cells.values():
        for pin, net in cell["pins"].items():
            expected[f"{cell['name']}:{pin}"] = net
    sources = design["inputs"] + design["phases"] + design.get("evaluates", [])
    for port in sources + design["outputs"]:
        expected[port] = port

    nets = defaultdict(dict)
    for row in (folder / "pins.tsv").read_text().splitlines():
        net, pin, direction = row.split("\t")
        if expected.pop(pin, None) != net or direction not in ("INPUT", "OUTPUT"):
            raise ValueError(f"Unexpected connection {row}")
        nets[net][pin] = direction.lower()
    if expected:
        raise ValueError(f"Missing mapped pins {expected}")
    for port in sources:
        if nets[port][port] != "output":
            raise ValueError(f"Expected source port {port}")
    for port in design["outputs"]:
        if nets[port][port] != "input":
            raise ValueError(f"Expected sink port {port}")
    unused = set(design.get("unused_inputs", []))
    if not unused <= set(design["inputs"]):
        raise ValueError("Expected unused ports to be data inputs")
    for net, pins in nets.items():
        if net in unused:
            if pins != {net: "output"}:
                raise ValueError(f"Unexpected connection on unused input {net}")
            continue
        if len(pins) < 2 or list(pins.values()).count("output") != 1:
            raise ValueError(f"Expected one driver and at least one load on {net}")

    rc, _ = extract((folder / "design.spef").read_text(), nets)
    if not any(net["coupling_ff"] for net in rc.values()):
        raise ValueError("Missing coupling capacitance")
    stats = dict(row.split(maxsplit=1) for row in (folder / "layout.tsv").read_text().splitlines())
    dbu = int(stats["dbu"])
    placement = {}
    area = Counter()
    physical = Counter()
    for row in (folder / "cells.tsv").read_text().splitlines():
        kind, name, master, orient, *coords = row.split("\t")
        x, y, width, height = map(int, coords)
        area[kind] += width * height
        if kind == "physical":
            if not master.startswith(("sky130_fd_sc_hd__fill_", "sky130_fd_sc_hd__tapvpwrvgnd_")):
                raise ValueError(f"Unexpected added cell {name} {master}")
            physical[master] += 1
            continue
        kind = cells[name]["type"]
        expected_master = kind if kind == "pulse_relay" else "sky130_fd_sc_hd__" + kind
        if master != expected_master:
            raise ValueError(f"Changed master for {name}")
        placement[name] = dict(master=master, orient=orient, x_um=x/dbu, y_um=y/dbu,
                               width_um=width/dbu, height_um=height/dbu)
    if placement.keys() != cells.keys():
        raise ValueError("Incomplete placement")
    if int(stats["rail_pins"]) != 2 * (len(cells) + sum(physical.values())):
        raise ValueError("Expected VPWR and VGND on each cell")
    write_json(folder / "placement.json", placement)
    write_json(folder / "nets.json", nets)
    write_json(folder / "rc.json", rc)
    summary = dict(
        top="dot4_sr", cells=len(cells), cell_counts=Counter(c["type"] for c in cells.values()),
        physical_cells=physical, rail_pins=int(stats["rail_pins"]), nets=len(nets),
        signal_pins=sum(map(len, nets.values())), drc=0, antennas=0, routed=True,
        coupling_ff=round(sum(net["coupling_ff"] for net in rc.values()) / 2, 6),
        cell_area_um2=area["logic"] / dbu**2,
        occupied_area_um2=sum(area.values()) / dbu**2,
    )
    for region in ("Core", "Die"):
        width, height = map(int, stats[region].split())
        summary[region.lower() + "_area_um2"] = width * height / dbu**2
    summary["utilization"] = summary["cell_area_um2"] / summary["core_area_um2"]
    return summary


def port_groups(design, interface):
    """Bind the flattened RTL port order to the physical data and pulse pins."""
    for key in ("inputs", "outputs", "unused_inputs"):
        if design.get(key, []) != interface.get(key, []):
            raise ValueError(f"Interface and mapping disagree on {key}")
    groups = [design["inputs"], design["outputs"], design["phases"], design.get("evaluates", [])]
    pins = [pin for group in groups for pin in group]
    if len(set(pins)) != len(pins) or any(not re.fullmatch(r"\w+", pin) for pin in pins):
        raise ValueError("Expected distinct scalar port names")
    inputs, outputs, phases, evaluates = groups
    return dict(SR_INPUTS=" ".join(inputs), SR_OUTPUTS=" ".join(outputs),
                SR_PHASES=" ".join(phases), SR_EVALS=" ".join(evaluates))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variant", type=Path, help="directory with mapped.v and design.json")
    parser.add_argument("--util", type=float, default=0.32, help="target logic area / core area")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--wave-place", type=Path, help="JSON plan for relay-aware placement")
    parser.add_argument("--wave-route", type=Path, help="JSON plan for pulse-aware routing")
    parser.add_argument("--fast-lef", type=Path, default=PULSE.with_suffix(".lef"),
                        help="pulse_relay LEF for the mixed layout")
    parser.add_argument("--fast-lib", type=Path, default=Path(__file__).with_suffix(".lib"),
                        help="pulse_relay Liberty for linking")
    args = parser.parse_args()
    if not 0.1 <= args.util <= 0.5 or args.threads < 1:
        parser.error("use 0.1–0.5 utilization and at least one thread")
    design = json.loads((args.variant / "design.json").read_text())
    pulse = any(cell["type"] == "pulse_relay" for cell in design["cells"])
    if pulse:
        for path in (args.fast_lef, args.fast_lib, args.fast_lef.with_suffix(".spice")):
            if not path.is_file():
                parser.error(f"Missing pulse_relay input {path}")
    pdk = Path(os.getenv("SKY130HD", OPENROAD / "test/sky130hd")).resolve()
    exe = os.getenv("OPENROAD", str(OPENROAD / "build/bin/openroad"))
    env = dict(os.environ, SKY130HD=str(pdk), SR_UTIL=str(args.util),
               SR_PYTHON=sys.executable)
    if YAML.is_dir():
        env["LD_LIBRARY_PATH"] = os.pathsep.join(filter(None, (str(YAML), env.get("LD_LIBRARY_PATH"))))
    folder = args.variant.resolve() / "route"
    folder.mkdir()
    for name in ("mapped.v", "design.json"):
        shutil.copyfile(args.variant / name, folder / name)
    interface = args.variant / "interface.json"
    if interface.is_file():
        shutil.copyfile(interface, folder / interface.name)
        env.update(port_groups(design, json.loads((folder / interface.name).read_text())))
    if pulse:
        shutil.copyfile(args.fast_lef, folder / "fast.lef")
        shutil.copyfile(args.fast_lib, folder / "fast.lib")
        shutil.copyfile(args.fast_lef.with_suffix(".spice"), folder / "pulse_relay.spice")
    shutil.copyfile(Path(__file__).with_suffix(".tcl"), folder / "route.tcl")
    platform = {name: digest(pdk / name) for name in PLATFORM}
    hooks = {}
    for name, plan in (("wave_place", args.wave_place), ("wave_route", args.wave_route)):
        if plan is None:
            continue
        if name == "wave_place":
            from surfing.single_rail import wave_place as hook
        else:
            from surfing.single_rail import wave_route as hook
        for suffix in (".py", ".tcl"):
            filename = name + suffix
            shutil.copyfile(Path(__file__).with_name(filename), folder / filename)
        shutil.copyfile(plan, folder / (name + ".json"))
        hook.prepare(folder, design)
        hooks[name] = hook
    command = [exe, "-no_init", "-threads", str(args.threads), "-exit", "route.tcl"]
    (ROOT / "build/surfing").mkdir(parents=True, exist_ok=True)
    with (ROOT / "build/route.lock").open("a") as route_lock, \
            (ROOT / "build/surfing/spice.lock").open("a") as spice_lock:
        # Match the lock order when the compiler launches a route under the SPICE lock.
        fcntl.flock(spice_lock, fcntl.LOCK_EX)
        fcntl.flock(route_lock, fcntl.LOCK_EX)
        with (folder / "route.log").open("w") as log:
            run = subprocess.run(command, cwd=folder, env=env, stdout=log, stderr=subprocess.STDOUT)
    if run.returncode:
        print(f"OpenROAD failed. Inspect {folder / 'route.log'}")
        return run.returncode
    if platform != {name: digest(pdk / name) for name in PLATFORM}:
        raise ValueError("Platform changed during routing")
    summary = audit(folder)
    for name, hook in hooks.items():
        summary[name] = hook.audit(folder)
    summary.update(target_utilization=args.util, command=command, platform_sha256=platform,
                   sha256={path.name: digest(path) for path in folder.iterdir() if path.is_file()})
    write_json(folder / "summary.json", summary)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
