"""Export measured pin voltages for the first command in the CPU trace."""

import json
import sys
from argparse import ArgumentParser
from bisect import bisect_right
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact.design import circuit
from surfing.dot8.bench import FIRST, HERE, PERIOD, reg
from surfing.tile import trace
from surfing.tile.measure import expected

BLUE = "#185895"
TEAL = "#006c64"
AMBER = "#b6490a"
PINS = [
    ("CPU clock", "slow_clk", BLUE),
    ("Local clock", "clk", BLUE),
    ("Upper half select", "select", BLUE),
    ("Launch strobe", "f0", BLUE),
    ("TX0 one", "t0", TEAL),
    ("TX0 zero", "n0", AMBER),
    ("L4 carry 217 one", "t217", TEAL),
    ("L1 product 67 zero", "n67", AMBER),
    ("L6 sum 247 one", "t247", TEAL),
    ("Receiver 3 one", "pin_xrx3_one", TEAL),
    ("Receiver 3 zero", "pin_xrx3_zero", AMBER),
    ("Macro clock 3", "pin_xout3_clk", BLUE),
    ("Save clock 3", "save0", BLUE),
    ("Macro Q3", "out3", AMBER),
    ("Saved Q3", "first3", TEAL),
]


def reduce_points(points):
    """Keep measured samples until linear segments deviate by at most 5 mV."""
    keep = {0, len(points) - 1}
    work = [(0, len(points) - 1)]
    while work:
        i, j = work.pop()
        a, u = points[i]
        b, v = points[j]
        slope = (v - u) / (b - a)
        error, k = max(
            (
                (abs(value - u - slope * (when - a)), k)
                for k, (when, value) in enumerate(points[i + 1 : j], i + 1)
            ),
            default=(0, None),
        )
        if error > 5:
            keep.add(k)
            work.extend([(i, k), (k, j)])
    return [points[k] for k in sorted(keep)]


def capture_overlap(t, s):
    """Sample the first two useful arithmetic waves at the same saved timestep."""
    g = circuit("cut2", 480, name="dot4")["graph"]
    k = bisect_right(t, FIRST + 2950) - 1
    sample = t[k]
    pins = {}
    for node in g["nodes"]:
        if node["level"] not in (1, 6):
            continue
        i = node["id"]
        pair = [f"t{i}", f"n{i}"]
        events = trace.events(pair, {p: trace.edges(t, s[p], 0.9) for p in pair})
        edge = int(node["level"] == 1)
        begin, width, value = events[edge]
        active, quiet = pair[1 - value], pair[value]
        a, start, end = reg.band(t, s[active], sample, 1.8)
        b, left, right = reg.band(t, s[quiet], sample, 1.8)
        if (a, b) != (1, 0) or not begin < sample < begin + width:
            raise ValueError(f"expected pulse {edge} on {active}")
        pins[str(i)] = [
            round(s[pair[0]][k] * 1000, 3),
            round(s[pair[1]][k] * 1000, 3),
            begin,
            round(begin + width, 3),
            round(max(start, left), 3),
            round(min(end, right), 3),
        ]
    return dict(sample_ps=round(sample, 3), pins=pins)


def check_overlap(row, data):
    """Recover the simultaneous vectors in ascending gate order, LSB first."""
    g = circuit("cut2", 480, name="dot4")["graph"]
    stamps = data["pins"]
    sample = data["sample_ps"]
    summary = {}
    for level, launch in ((1, 1), (6, 0)):
        truth = expected(g, row["source"]["words"][launch])
        gates = [n["id"] for n in g["nodes"] if n["level"] == level]
        value = 0
        for j, i in enumerate(gates):
            one, zero, start, stop, left, right = stamps[str(i)]
            if not (start < left <= sample <= right < stop):
                raise ValueError(f"no joint sample on gate {i}")
            if min(one, zero) > 180 or max(one, zero) < 1620 or int(one > zero) != truth[i]:
                raise ValueError(f"wrong level {level} rail on gate {i}")
            value |= int(one > zero) << j
        summary[f"level_{level}"] = hex(value)
    if len(stamps) != 78:
        raise ValueError("expected 64 products and 14 level-six outputs")
    summary["common_ps"] = [max(x[4] for x in stamps.values()), min(x[5] for x in stamps.values())]
    return summary


def markers(row, joint):
    """Return absolute times on the same scale as the voltage samples."""
    return dict(
        **check_overlap(row, joint),
        copy_ps=row["pins"][0]["bits"][3][1],
        sample_ps=row["reads"][0]["sample_ps"],
    )


def export(raw, row):
    if trace.payload_sha256(raw) != row["samples_sha256"]:
        raise ValueError("not the archived CPU transient")
    t, s = trace.read_raw(raw, row["source"]["stop_ps"])
    data = {}
    for _, pin, _ in PINS:
        data[pin] = reduce_points(
            [
                [round(x, 3), round(1000 * y, 2)]
                for x, y in zip(t, s[pin], strict=True)
                if FIRST - 300 <= x <= FIRST + PERIOD + 440
            ]
        )
    joint = capture_overlap(t, s)
    return dict(
        samples_sha256=row["samples_sha256"],
        issue_ps=FIRST,
        markers=markers(row, joint),
        overlap=joint,
        time_unit="ps",
        voltage_unit="mV",
        max_linear_error_mv=5,
        signals=data,
    )


def render(series):
    """Render the exported voltage points on a common time axis."""
    left = 202

    def x(t):
        return left + 0.146 * t

    def label(x, y, txt, size=14, color="#263b4a", weight=400, anchor="start"):
        lines.append(
            f'<text x="{x:g}" y="{y}" text-anchor="{anchor}" fill="{color}" font-size="{size}" font-weight="{weight}">{txt}</text>'
        )

    lines = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 804" font-family="DejaVu Sans, sans-serif">',
        "<title>Measured DOT8 voltages between two CPU samples</title>",
        "<desc>Level 1 of the second wave overlaps level 6 of the first. The saved result bit stays high after the macro result bit changes to zero.</desc>",
        '<rect width="1200" height="804" fill="white"/>',
    ]
    label(22, 34, "Two four-lane reductions on one routed dot product", 23, weight=700)
    label(
        22,
        59,
        "First CPU request   •   1.80 V, 25 °C   •   0 to 1.8 V per row   •   time from issue in ps",
        15,
    )
    for pos in range(0, 6000, 1000):
        lines.append(f'<path d="M{x(pos)} 116V763" stroke="#d5dfe2" stroke-dasharray="3 4"/>')
        label(x(pos), 786, str(pos), anchor="middle")
    events = series["markers"]
    begin, end = (a - FIRST for a in events["common_ps"])
    for pos, name, shade, color in [
        (0, "Issue", "#e8f1fa", BLUE),
        ((begin + end) / 2, "Waves overlap", "#e6f4ef", TEAL),
        (events["copy_ps"] - FIRST, "Save bit 3", "#fff0e6", AMBER),
        (events["sample_ps"] - FIRST, "CPU sample", "#e8f1fa", BLUE),
    ]:
        w = 142 if name == "Waves overlap" else 124
        cx = x(pos)
        lines.append(f'<rect x="{cx - w / 2:g}" y="78" width="{w}" height="28" rx="5" fill="{shade}"/>')
        label(cx, 97, name, 14, color, 700, "middle")
        if name == "Waves overlap":
            lines.append(
                f'<rect x="{x(begin):g}" width="{x(end) - x(begin):g}" y="112" height="651" fill="#bcdfd3"/>'
            )
        lines.append(
            f'<path d="M{cx:g} 106V763" stroke="{color}" stroke-opacity=".7" stroke-dasharray="4 3"/>'
        )
    label(x(PERIOD), 786, str(PERIOD), 14, BLUE, 700, "middle")
    for j, (name, pin, color) in enumerate(PINS):
        base = 150 + 43 * j
        label(22, base - 8, name, 14, color, 600)
        lines.append(f'<path d="M160 {base}H1170" stroke="#e8edef"/>')
        pts = " ".join(f"{x(t - FIRST):.1f},{base - 26 * v / 1800:.1f}" for t, v in series["signals"][pin])
        lines.append(
            f'<polyline id="{pin}" points="{pts}" fill="none" stroke="{color}" stroke-width="1.8" stroke-linejoin="round"/>'
        )
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("raw", type=Path)
    p.add_argument("out", type=Path)
    args = p.parse_args()
    row = reg.read(HERE / "cpu.json")
    series = export(args.raw, row)
    args.out.mkdir(exist_ok=True, parents=True)
    (args.out / "waveform.json").write_text(
        json.dumps(series, separators=(",", ":"), allow_nan=False) + "\n"
    )
    (args.out / "waveform.svg").write_text(render(series))


if __name__ == "__main__":
    main()
