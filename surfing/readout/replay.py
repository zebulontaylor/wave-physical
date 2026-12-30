"""Drive transistor receivers with recorded output rail voltages at TT, 480 ps."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.reference import hd
from surfing.tile import run, trace

BUILD = run.sweep.BUILD / "readout"
TT = run.SURF / "optimized/traces/fanout_tt_tile_taper_wn1.15_480ps.json"
# Period and offsets refer to the original launch clock at the spine root.
PERIOD = 480
STEP = 3
CASES = {
    "one": dict(banks=1, cell="clkinv_4", fanout=2, wire_ff=4, width_ps=220),
    "two": dict(banks=2, cell="clkbuf_4", fanout=10, wire_ff=26, width_ps=450),
}


def digest(data):
    return sha256(data).hexdigest()


def simplify(time, values):
    """Drop samples only where linear interpolation stays within 2 mV."""
    points = [(round(t * 1000), round(v * 1000)) for t, v in zip(time, values, strict=True)]
    if any(a[0] >= b[0] for a, b in zip(points, points[1:])):
        raise ValueError("duplicate sample after rounding to fs")

    def split(i, j):
        if j <= i + 1:
            return [points[i]]
        x, y = points[i]
        x1, y1 = points[j]
        err, k = max(
            (abs((points[n][1] - y) * (x1 - x) - (points[n][0] - x) * (y1 - y)), n)
            for n in range(i + 1, j)
        )
        return [points[i]] if err <= 2 * (x1 - x) else split(i, k) + split(k, j)

    return split(0, len(points) - 1) + [points[-1]]


def extract(work, data):
    path = work / "trace.raw"
    if (
        hd.digest(work / "run.sp") != data["deck_sha256"]
        or trace.payload_sha256(path) != data["samples_sha256"]
        or data["source"]["period_ps"] != PERIOD
        or data["supply_v"] != 1.8
        or data["temperature_c"] != 25
    ):
        raise ValueError("unexpected source trace")
    time, volts = trace.read_raw(path, data["source"]["stop_ps"])
    rails = {}
    for pair in data["pins"]["outputs"]:
        for pin in pair:
            if trace.edges(time, volts[pin], 0.9) != data["edges"][pin]:
                raise ValueError(f"unexpected timing of {pin}")
            rails[pin] = simplify(time, volts[pin])
    return dict(
        deck_sha256=data["deck_sha256"],
        samples_sha256=data["samples_sha256"],
        source=data["source"],
        outputs=data["pins"]["outputs"],
        rails=rails,
    )


def check_source(stream, data, *, bits=40):
    if (
        stream["deck_sha256"] != data["deck_sha256"]
        or stream["samples_sha256"] != data["samples_sha256"]
        or stream["source"] != data["source"]
        or stream["outputs"] != data["pins"]["outputs"]
        or len(stream["rails"]) != 2 * bits
        or len(stream["outputs"]) != bits
    ):
        raise ValueError("wrong source")
    expected = [run.graph.reference("tile", w) for w in stream["source"]["words"]]
    widths, reconstructed, shifts = [], {}, []
    for pin, points in stream["rails"].items():
        t = [a / 1000 for a, b in points]
        v = [b / 1000 for a, b in points]
        if not (
            t[0] == 0 < t[-1] == stream["source"]["stop_ps"] and all(b > a for a, b in zip(t, t[1:]))
        ):
            raise ValueError(f"bad PWL for {pin}")
        row = reconstructed[pin] = trace.edges(t, v, 0.9)
        widths.extend(trace.widths(data["edges"][pin]))
        for key in ("rise_ps", "fall_ps"):
            shifts.extend(abs(a - b) for a, b in zip(row[key], data["edges"][pin][key], strict=True))
        if min(row["peak_v"], default=1.8) < 1.62:
            raise ValueError(f"runt on {pin}")
    for i, pair in enumerate(stream["outputs"]):
        if [e[2] for e in trace.events(pair, reconstructed)] != [w >> i & 1 for w in expected]:
            raise ValueError(f"wrong arithmetic on {pair}")
    if max(shifts) > 0.5:
        raise ValueError("rail interpolation shifted an edge by over 0.5 ps")
    return dict(rail_width_ps=[min(widths), max(widths)], max_edge_shift_ps=round(max(shifts), 3))


def roots(stream):
    source = stream["source"]
    return [source["rise_ps"] + i * source["period_ps"] for i in range(len(source["words"]))]


def clock(bank, phase, config, stream):
    # Inverting leaves take low pulses. The two-bank tree takes high pulses.
    inactive, active = (1.8, 0) if config["banks"] == 1 else (0, 1.8)
    lines = [f"Vsrc{bank} src{bank} 0 PWL(0 {inactive}"]
    for t in roots(stream)[bank :: config["banks"]]:
        a = t + phase - 15
        b = a + config["width_ps"]
        lines.append(f"+ {a}p {inactive} {a+30}p {active} {b}p {active} {b+30}p {inactive}")
    return "\n".join(lines) + ")"


def rail_sources(stream):
    lines = [
        "TT480 readout",
        ".option scale=1u klu",
        ".temp 25",
        ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
        '.include "models.spice"',
        '.include "and.spice"',
        '.include "hd.spice"',
        '.include "io.spice"',
        "Vdd vdd 0 1.8",
        "Vclear clear 0 PWL(0 1.8 100p 1.8 130p 0)",
    ]
    for pin, points in stream["rails"].items():
        lines.append(f"V{pin} {pin} 0 PWL(")
        for i in range(0, len(points), 6):
            lines.append("+ " + " ".join(f"{t}f {v}m" for t, v in points[i : i + 6]))
        lines[-1] += ")"
        lines.append(f".save v({pin})")
    return lines


def deck(stream, kind, phase):
    config = CASES[kind]
    lines = rail_sources(stream)
    for i, (one, zero) in enumerate(stream["outputs"]):
        lines += [f"Xrx{i} {one} {zero} clear d{i} vdd surf_rx", f"Cd{i} d{i} 0 6f", f".save v(d{i})"]
    for bank in range(config["banks"]):
        lines += [clock(bank, phase, config, stream), f".save v(src{bank})"]
        for i in range(len(stream["outputs"])):
            leaf = f"clk{bank}_{i//config['fanout']}"
            if i % config["fanout"] == 0:
                lines.extend(
                    [
                        f"X{leaf} src{bank} 0 0 vdd vdd {leaf} {config['cell']}",
                        f"C{leaf} {leaf} 0 {config['wire_ff']}f",
                        f".save v({leaf})",
                    ]
                )
            q = f"q{bank}_{i}"
            lines += [f"X{q} {leaf} d{i} 0 0 vdd vdd {q} dfxtp_1", f"C{q} {q} 0 6f", f".save v({q})"]
    stop = stream["source"]["stop_ps"]
    lines += [
        ".control",
        "set num_threads=1",
        f"tran {STEP}p {stop}p 0 {STEP}p",
        "write trace.raw all",
        "rusage all",
        "quit",
        ".endc",
        ".end",
    ]
    return "\n".join(lines) + "\n"


def simulate(stream, kind, phase, dest):
    dest.mkdir(parents=True, exist_ok=False)
    ports = hd.stage(dest, "tt")
    if (
        ports["dfxtp_1"] != "CLK D VGND VNB VPB VPWR Q".split()
        or ports["clkinv_4"] != "A VGND VNB VPB VPWR Y".split()
        or ports["clkbuf_4"] != "A VGND VNB VPB VPWR X".split()
    ):
        raise ValueError("unexpected pin order")
    (dest / "io.spice").write_bytes((run.SURF / "io/io.spice").read_bytes())
    (dest / "run.sp").write_text(deck(stream, kind, phase))
    run.simulate(dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=CASES)
    parser.add_argument("phase", type=int)
    parser.add_argument("work", type=Path)
    parser.add_argument("--input", type=Path, default=HERE / "fanout.json")
    parser.add_argument("--extract", type=Path)
    args = parser.parse_args()
    data = json.loads(TT.read_bytes())
    if args.extract:
        with args.input.open("x") as f:
            json.dump(extract(args.extract, data), f, separators=(",", ":"))
            f.write("\n")
    stream = json.loads(args.input.read_bytes())
    print(check_source(stream, data), flush=True)
    simulate(stream, args.kind, args.phase, args.work)
