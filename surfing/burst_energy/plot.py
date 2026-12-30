"""Plot cumulative VDD energy alongside the measured launch and capture clocks."""

import gzip
import json
from argparse import ArgumentParser
from itertools import pairwise
from pathlib import Path
from struct import iter_unpack

from surfing.burst_energy import adapter, connected
from surfing.dot8 import bench

INK = "#263b4a"
TEAL = "#006c64"
AMBER = "#b6490a"
BLUE = "#185895"


def render(folder):
    report = connected.verify(folder)
    ref = report["cases"]["original"]
    if not report["passed"] or ref["slots"] != [list(pair) for pair in bench.PATTERNS["cpu"]]:
        raise ValueError("plot needs the passing two-command CPU comparison")

    def x(t):
        return 177 + t * 838 / ref["source"]["stop_ps"]

    def y(pj):
        return 398 - pj * 0.33

    def text(px, py, value, color=INK, size=14, weight=400, anchor="start"):
        out.append(
            f'<text x="{px:.1f}" y="{py:.1f}" text-anchor="{anchor}" fill="{color}" '
            f'font-size="{size}" font-weight="{weight}">{value}</text>'
        )

    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 650" font-family="DejaVu Sans, sans-serif">',
        "<title>DOT8 supply energy for two consecutive commands</title>",
        "<desc>Gating the last three launch pulses reduces energy while preserving all five receiver clocks.</desc>",
        '<rect width="1200" height="650" fill="white"/>',
    ]
    text(26, 39, "Two arithmetic launches, five receiver clocks", size=25, weight=700)
    text(
        26,
        68,
        f"SKY130 TT   •   1.8 V   •   25 °C   •   Select load {ref['select_ff']} fF   •   Cumulative VDD energy in pJ",
    )
    for i, caption in enumerate(("Issue 1", "Read 1 and issue 2", "Read 2")):
        px = x(bench.FIRST + i * bench.PERIOD)
        text(px, 106, caption, BLUE, 14, 700, "middle")
        out.append(f'<path d="M{px:.1f} 115V584" stroke="#8eabb8" stroke-dasharray="4 4"/>')
    for tick in range(0, 801, 200):
        text(160, y(tick) + 5, tick, anchor="end")
        out.append(f'<path d="M177 {y(tick)}H1015" stroke="#d9e2e8"/>')
    for key, color, label in (("original", AMBER, "Original"), ("gated", TEAL, "Gated")):
        samples = gzip.decompress((folder / f"{key}.iv.gz").read_bytes())
        points, total = [], 0
        for (a, u), (b, v) in pairwise(iter_unpack("<dd", samples)):
            total -= (b - a) * (u + v) * ref["supply_v"] / 2
            points.append(f"{x(b):.1f},{y(total):.1f}")
        if round(total, 6) != report["power"][key]["total_pj"]:
            raise ValueError("integral differs")
        out.append(
            f'<polyline points="177,398 {" ".join(points)}" fill="none" stroke="{color}" '
            f'stroke-width="3.3" stroke-linejoin="round"/>'
        )
        text(1031, y(total) - 7, label, color, 15, 700)
        text(1031, y(total) + 15, f"{total:.1f} pJ", color, 16)
    for i, (key, pin, caption, color) in enumerate(
        (
            ("original", "f0", "Original launch", AMBER),
            ("gated", "f0", "Gated launch", TEAL),
            ("original", "pin_xout3_clk", "Original capture", AMBER),
            ("gated", "pin_xout3_clk", "Gated capture", TEAL),
        )
    ):
        clk = json.loads(gzip.decompress((folder / f"{key}.clocks.json.gz").read_bytes()))
        py = 447 + 41 * i
        text(26, py - 4, caption, color, 14, 600)
        pulses = "".join(f"H{x(a):.1f}v-20H{x(b):.1f}v20" for a, b in zip(*clk[pin]["50"], strict=True))
        out.append(f'<path d="M177 {py}{pulses}H1015" fill="none" stroke="{color}" stroke-width="2"/>')
    for t in range(0, 14000, 2000):
        text(x(t), 605, t // 1000, anchor="middle")
    text(x(13980), 605, "13.98", anchor="middle")
    text(
        177,
        635,
        "Time in ns   •   Launch at TX0 and capture at output bit 3, using half-supply crossings",
    )
    out.append("</svg>")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path, nargs="?", default=adapter.HERE / "cpu_trim")
    args = p.parse_args()
    (args.folder / "energy.svg").write_text(render(args.folder))
