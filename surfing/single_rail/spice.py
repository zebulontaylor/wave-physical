"""Replay a routed dot product with ideal phase sources and coupled interconnect."""

import argparse
import fcntl
import json
import re
from pathlib import Path
from urllib.request import urlopen

from surfing.extracted import network
from surfing.reference import check_cells, hd
from surfing.tile import run
from surfing.wires import report

POWER = dict(VGND="0", VNB="0", VPB="vdd", VPWR="vdd")
EXTRA = {
    "dlxtp_1": "4f9a53e383528101109fb464f529a13e4c39a6fcfe700f50d038cd9094c4043a",
    "inv_1": "1099e3641c46d241852db47974540b3ad161e20e01b74f2fd5cc152627011909",
    "maj3_1": "fb0421bfc53b9c1d66ded1adf7b510960437a153e3f62e4192d57c42f7cb4aa8",
    "a22oi_2": "8b6a9bd71cd89d0e3ef9c38b52bd107c7a886737cde3d60290efbd5886bd5c19",
    "a22oi_4": "3613c24372bab27284ddd11692d6753765d2fab30bf4fd04d13353a6ef69a6ee",
    "and2_2": "42df530b4d43f1383d0ca21658543423b5314d381aaa89fc5b4814ab9aa342d2",
    "and2_4": "e730a8f223306b9868cedb3f12f258faf35af25c07f86610b1fe190076831ba1",
    "inv_2": "3f43c8487f2eb480193f14957db59d40a0fe92b0ee3f2c88f2b3f0d8db3c14f1",
    "inv_4": "13687b7e8832492c380843714743fb6910d11f39c611752ac97f9031145aecb8",
    "maj3_2": "761dba1f6ffa5bbee5efd95b8fcbe5b9a312687e42a537030c7b79987486035b",
    "maj3_4": "b1639e646d6c261461913cc5e6686d1ad64168c5fd45bc87b4e3a9eecf48b729",
    "nand2_2": "90624697a8d4d7f5864eb3b1bdb776a791b3c745d961beb95e166819bce1490e",
    "nand2_4": "dbf7b9083d8ed428a5746d788390fe7518522aa95b7d1cc2986f253c5286c9c3",
    "nor2_2": "2a78a9dcc14d7a64f497e1c810003f13f0755a8866dc0588818501670c2da3a4",
    "nor2_4": "ad22a2b9562afdf8f7357326f844dd83a28490e334872feff47eb6bf1633fb76",
    "o22ai_2": "63d11b51f98638f3b44a023a2b4849a79a12b529e8e6457835d91a6fb3d5cccb",
    "o22ai_4": "917d00d830d656467acdf92787f2ed8c354c3c91655c30bfd794914ddf8ce65b",
    "xnor2_2": "16c01b1fab6cfeda204275dc663be02115c69da65a932c1912299ef13b47f5d3",
    "xnor2_4": "92277ea0aca67a2a3b7f5c4115ef639b1ddbb91027040cb2acc7681021abafd0",
    "xor2_2": "ed691c069f9662b85c18eb7c463f7bafd1cd1a08524fb5c06a6754c87cca37ad",
    "xor2_4": "7b2a22039315dd148d11f778342622b9e3122a27974cc99da0f7bd79a89a34f3",
}
# Measured with area/measure_hd.py on the GDS at hd.REV.
LATCH = {
    "gds_sha256": "895aa5336bea95cc6fecc48291b71e9089b0d4f0231024f8d0038b7a5413b452",
    "n": dict(fingers=9, width_nm=4060, max_width_nm=650, lengths_nm=[150]),
    "p": dict(fingers=9, width_nm=5820, max_width_nm=1000, lengths_nm=[150]),
}
# The two carry families have the same finger counts and widths at each drive.
CARRY_GEOMETRY = {
    "a22oi_2": {
        "gds_sha256": "694be4f251fdb96f9e2e15ffc2f1b7fb9bb0218b37069da72a55049a6447d4c4",
        "n": dict(fingers=8, width_nm=5200, max_width_nm=650, lengths_nm=[150]),
        "p": dict(fingers=8, width_nm=8000, max_width_nm=1000, lengths_nm=[150]),
    },
    "a22oi_4": {
        "gds_sha256": "09c5cbb3a31987d1fe1f8bbfce47233efa416d29ae99a522c042d72ee6bf12d2",
        "n": dict(fingers=16, width_nm=10400, max_width_nm=650, lengths_nm=[150]),
        "p": dict(fingers=16, width_nm=16000, max_width_nm=1000, lengths_nm=[150]),
    },
    "o22ai_2": {
        "gds_sha256": "7c14a98c9f52ff1ab03bda82665964299dc6e016173b85f30fa61f3ebc18ceca",
        "n": dict(fingers=8, width_nm=5200, max_width_nm=650, lengths_nm=[150]),
        "p": dict(fingers=8, width_nm=8000, max_width_nm=1000, lengths_nm=[150]),
    },
    "o22ai_4": {
        "gds_sha256": "69459a39965b71ef57e9008b14fbb5cc6ad24fd60319001ea8d434b434315434",
        "n": dict(fingers=16, width_nm=10400, max_width_nm=650, lengths_nm=[150]),
        "p": dict(fingers=16, width_nm=16000, max_width_nm=1000, lengths_nm=[150]),
    },
}


def translate_latch():
    """Apply the reference DFF pass-device convention to the three latch NFETs."""
    text = (hd.CACHE / (hd.PREFIX + "dlxtp_1.spice")).read_text()
    header, body = text.split(".subckt ")
    label, *pins = body.splitlines()[0].split()
    if label != hd.PREFIX + "dlxtp_1":
        raise ValueError("unexpected latch subcircuit")
    lines = [header, ".subckt dlxtp_1 " + " ".join(pins)]
    widths = {"n": [], "p": []}
    passes = 0
    for row in body.splitlines()[1:]:
        if row == ".ends":
            break
        inst, d, g, s, b, model, w, length = row.split()
        if length != "l=150000u":
            raise ValueError(f"unexpected latch length at {inst}")
        width = float(w.removeprefix("w=").removesuffix("u")) / 1e6
        if model == hd.PR + "special_nfet_01v8":
            if width != .36:
                raise ValueError(f"unexpected pass device at {inst}")
            model = hd.PR + "nfet_01v8"
            passes += 1
        if model not in (hd.PR + "nfet_01v8", hd.PR + "pfet_01v8_hvt"):
            raise ValueError(f"unexpected latch primitive at {inst}")
        widths[model[len(hd.PR)]].append(round(width * 1000))
        area, perimeter = .29 * width, 2 * (width + .29)
        lines.append(f"M{inst[1:]} {d} {g} {s} {b} {model}__model w={width} l=0.15"
                     f" ad={area:g} as={area:g} pd={perimeter:g} ps={perimeter:g}"
                     " nrd=0 nrs=0 sa=0 sb=0 sd=0 nf=1")
    for polarity, fingers in widths.items():
        if LATCH[polarity] != dict(fingers=len(fingers), width_nm=sum(fingers),
                                  max_width_nm=max(fingers), lengths_nm=[150]):
            raise ValueError("latch SPICE/GDS geometry mismatch")
    if passes != 3:
        raise ValueError("unexpected latch pass device count")
    return pins, "\n".join(lines + [".ends", ""])


def stage_models(dest, corner, kinds):
    """Use the reference model bins and check every cell against its layout."""
    available = set(hd.fetch())
    for kind in kinds - available:
        checksum = EXTRA[kind]
        file = hd.PREFIX + kind + ".spice"
        path = hd.CACHE / file
        if not path.exists():
            url = f"{hd.HD}/cells/{kind.split('_')[0]}/{file}"
            with urlopen(url, timeout=30) as response:
                data = response.read()
            if hd.sha256(data).hexdigest() != checksum:
                raise ValueError(f"unexpected model at {url}")
            path.write_bytes(data)
        if hd.digest(path) != checksum:
            raise ValueError(f"unexpected cached model {file}")

    hd.shared.stage(dest, corner)
    geometry = json.loads((hd.HERE.parent / "area/hd.json").read_text())["cells"]
    geometry.update(CARRY_GEOMETRY)
    parts = [hd.hvt_models(corner)]
    ports = {}
    for kind in sorted(kinds):
        if kind == "dlxtp_1":
            ports[kind], cell = translate_latch()
        else:
            ports[kind], cell = hd.translate(kind, geometry[kind])
        parts.append(cell)
    (dest / "hd.spice").write_text("\n".join(parts))
    return ports


def stage_relay(dest, route, checksum):
    """Keep the extracted devices and capacitors, using the shared BSIM bins."""
    path = route / "pulse_relay.spice"
    if hd.digest(path) != checksum:
        raise ValueError("stale pulse relay model")
    text = path.read_text()
    header, = re.findall(r"^\.subckt pulse_relay (.+)$", text, re.M)
    if header.split() != ["D", "E", "FAST", "X", "vdd"]:
        raise ValueError("unexpected relay model ports")
    text, count = re.subn(
        r"^X(\S+\s+\S+\s+\S+\s+\S+\s+\S+\s+sky130_fd_pr__[np]fet_01v8)\s+",
        r"M\1__model nrd=0 nrs=0 sa=0 sb=0 sd=0 nf=1 ", text, flags=re.M)
    if not count or re.search(r"^X", text, re.M):
        raise ValueError("unsupported relay device")
    (dest / path.name).write_text(text)


def wiring(design, nets, spef):
    """Bind each device to its own terminal, including both ends of output wires."""
    expected = {port: port for group in ("inputs", "outputs", "phases", "evaluates")
                for port in design.get(group, [])}
    for cell in design["cells"]:
        for pin, net in cell["pins"].items():
            expected[f"{cell['name']}:{pin}"] = net
    actual = {pin: net for net, pins in nets.items() for pin in pins}
    if actual != expected or len(actual) != sum(map(len, nets.values())):
        raise ValueError("routed connectivity differs from design")
    report.extract(spef, nets)
    names = {pin: pin.lower() if pin == net else "pin_" + pin.replace(":", "_").lower()
             for pin, net in actual.items()}
    if len(set(names.values())) != len(names):
        raise ValueError("duplicate SPICE node")
    lines, stats = network.wires(dict(nets=nets), spef, names, coupled=True)
    return names, lines, stats


def source(name, initial, edges, slew, vdd):
    """Center each linear edge on its scheduled half-supply crossing."""
    points = [f"0 {initial*vdd}"]
    previous = initial
    for time, level in edges:
        if level == previous:
            continue
        points.append(f"{time-slew/2:.15g}p {previous*vdd} {time+slew/2:.15g}p {level*vdd}")
        previous = level
    return f"V{name} {name} 0 PWL(" + "\n+ ".join(points) + ")"


def controls(design, schedule, launches, names, vdd):
    """Generate the clock inputs and audit bounds for each physical bank."""
    period = schedule["period_ps"]
    phases = schedule["phases_ps"]
    pulse = "evaluates" in design
    widths = schedule["widths_ps"] if pulse else [schedule["width_ps"]] * len(phases)
    lines, stages, probes = [], [], set()

    def drive(root, start, width):
        if start < 0 or not 40 < width < period - 40:
            raise ValueError(f"overlapping or invalid phase edges on {root}")
        edges = [(launch + start + offset, level) for launch in launches
                 for offset, level in ((0, 1), (width, 0))]
        lines.append(source(root, 0, edges, 40, vdd))
        probes.add(names[root])

    banks = zip(design["phases"], phases, widths, schedule["stages"], strict=True)
    for i, (root, phase, width, bounds) in enumerate(banks):
        drive(root, phase, width)
        stage = dict(root=names[root], open_ps=phase, close_ps=phase + width,
                     min_leaf_ps=bounds["min_leaf_ps"])
        if pulse:
            evaluate = design["evaluates"][i]
            start, duration = schedule["eval_ps"][i], schedule["eval_width_ps"]
            drive(evaluate, start, duration)
            stage.update(eval_root=names[evaluate], eval_open_ps=start,
                         eval_close_ps=start + duration, pulses=[],
                         min_eval_ps=bounds["min_eval_ps"], x_late_ps=bounds["x_late_ps"],
                         reset_late_ps=bounds["reset_late_ps"])
        else:
            stage.update(latches=[], q_late_ps=bounds["q_late_ps"],
                         min_high_ps=bounds["min_high_ps"])
        stages.append(stage)
    if pulse and (len(design["evaluates"]) != len(stages) or len(schedule["eval_ps"]) != len(stages)):
        raise ValueError("missing or extra evaluation phases")
    return lines, stages, probes


def deck(design, schedule, words, ports, names, wires, expected, corner, step_ps, *, threads=1):
    if type(threads) is not int or threads < 1:
        raise ValueError("expected a positive ngspice thread count")
    period = schedule["period_ps"]
    if (not words or any(not 0 <= word < 1 << len(design["inputs"]) for word in words)
            or not 0 < step_ps <= 10 or not schedule["phases_ps"]):
        raise ValueError("invalid words, time step or phase schedule")
    launches = [period * (i + 1) for i in range(len(words))]
    vdd, temp = run.CORNERS[corner][:2]
    lines = check_cells.preamble(corner)
    pulse = "evaluates" in design
    if pulse:
        lines.append('.include "pulse_relay.spice"')
    clocks, stages, probes = controls(design, schedule, launches, names, vdd)
    lines.extend(clocks)
    # Allow a full period after the final phase closes for retention or reset.
    stop = launches[-1] + max(stage["close_ps"] for stage in stages) + period
    for i, name in enumerate(design["inputs"]):
        bits = [(word >> i) & 1 for word in words]
        lines.append(source(name, bits[0], zip(launches, bits), 30, vdd))

    storage = "pulses" if pulse else "latches"
    for cell in design["cells"]:
        name, kind = cell["name"], cell["type"]
        pins = {pin: names[f"{name}:{pin}"] for pin in cell["pins"]}
        connections = pins | ({"vdd": "vdd"} if kind == "pulse_relay" else POWER)
        if connections.keys() != set(ports[kind]):
            raise ValueError(f"wrong model pins for {name}")
        nodes = [connections[pin] for pin in ports[kind]]
        lines.append(" ".join(["X" + name, *nodes, kind]))
        if kind in ("dlxtp_1", "pulse_relay"):
            probes.update(pins.values())
            entry = {pin.lower(): node for pin, node in pins.items()}
            entry.update(name=name, values=[bits[name] for bits in expected])
            result = cell["pins"]["X" if pulse else "Q"]
            if result in design["outputs"]:
                entry["output"] = names[result]
                probes.add(entry["output"])
            stages[cell["stage"]][storage].append(entry)
    if not all(stage[storage] for stage in stages):
        raise ValueError("empty storage bank")
    outputs = {entry["output"]: entry["values"] for entry in stages[-1][storage]
               if "output" in entry}
    if outputs.keys() != set(design["outputs"]):
        raise ValueError("last bank does not drive all output ports")
    lines.extend(wires)
    lines.extend(f"Cout{i} {output} 0 6f" for i, output in enumerate(design["outputs"]))
    lines.append(".save i(vdd)")
    probes = sorted(probes)
    for i in range(0, len(probes), 24):
        lines.append(".save " + " ".join(f"v({node})" for node in probes[i:i+24]))
    lines.extend([".control", f"set num_threads={threads}", f"tran {step_ps}p {stop}p 0 {step_ps}p",
                  "write trace.raw all", "rusage all", "quit", ".endc", ".end", ""])
    meta = dict(corner=corner, supply_v=vdd, temperature_c=temp, stop_ps=stop,
                launches_ps=launches, period_ps=period, step_ps=step_ps,
                guard_ps=schedule["guard_ps"], stages=stages, words=words, outputs=outputs,
                data_slew_ps=30, phase_slew_ps=40, output_load_ff=6)
    return "\n".join(lines), meta


def load_route(variant):
    """Check the mapped design and extracted wiring before staging any models."""
    variant = Path(variant)
    route = variant / "route"
    summary = json.loads((route / "summary.json").read_text())
    for name in ("design.json", "nets.json", "design.spef", "placement.json"):
        if hd.digest(route / name) != summary["sha256"][name]:
            raise ValueError(f"stale route file {name}")
    if hd.digest(variant / "design.json") != summary["sha256"]["design.json"]:
        raise ValueError("mapping changed since routing")
    design = json.loads((route / "design.json").read_text())
    nets = json.loads((route / "nets.json").read_text())
    names, wires, stats = wiring(design, nets, (route / "design.spef").read_text())
    return design, summary, names, wires, stats


def stage(variant, routed, schedule, dest, words, expected, corner, step_ps, *, threads=1):
    """Write a coupled deck in an empty directory using the caller's relay values."""
    design, summary, names, wires, stats = routed
    route = Path(variant) / "route"
    dest = Path(dest)
    run.BUILD.parent.mkdir(parents=True, exist_ok=True)
    with (run.BUILD.parent / "spice.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        kinds = {cell["type"] for cell in design["cells"]}
        ports = stage_models(dest, corner, kinds - {"pulse_relay"})
        if "pulse_relay" in kinds:
            stage_relay(dest, route, summary["sha256"]["pulse_relay.spice"])
            ports["pulse_relay"] = ["D", "E", "FAST", "X", "vdd"]
    text, meta = deck(design, schedule, words, ports, names, wires, expected, corner, step_ps,
                      threads=threads)
    (dest / "run.sp").write_text(text)
    meta.update(area_um2=summary["cell_area_um2"], interconnect=stats, schedule=schedule,
                route_sha256=summary["sha256"], hd_revision=hd.REV,
                sha256={path.name: hd.digest(path) for path in [dest / "run.sp", *dest.glob("*.spice")]})
    return meta


def prepare(variant, schedule, dest, words, corner="tt", step_ps=10, *, threads=1):
    """Stage one burst in a fresh directory and return the transient audit inputs."""
    from surfing.single_rail import map as mapping

    routed = load_route(variant)
    words = list(words)
    expected = [mapping.evaluate(routed[0], word) for word in words]
    dest = Path(dest)
    dest.mkdir(parents=True)
    meta = stage(variant, routed, schedule, dest, words, expected, corner, step_ps, threads=threads)
    (dest / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    return meta


def simulate(dest, *, lock_path=None):
    dest = Path(dest)
    meta = json.loads((dest / "meta.json").read_text())
    run.BUILD.parent.mkdir(parents=True, exist_ok=True)
    lock_path = lock_path or run.BUILD.parent / "spice.lock"
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for name, checksum in meta["sha256"].items():
            if hd.digest(dest / name) != checksum:
                raise ValueError(f"changed simulation input {name}")
        run.simulate(dest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variant", type=Path)
    parser.add_argument("schedule", type=Path)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--words", nargs="+", type=lambda s: int(s, 0), required=True)
    parser.add_argument("--corner", choices=run.CORNERS, default="tt")
    parser.add_argument("--step-ps", type=int, default=10)
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    prepare(args.variant, json.loads(args.schedule.read_text()), args.dest, args.words,
            args.corner, args.step_ps)
    if not args.prepare_only:
        simulate(args.dest)


if __name__ == "__main__":
    main()
