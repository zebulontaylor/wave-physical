"""Render the critical pack134 samples from the archived ngspice payloads."""

from argparse import ArgumentParser
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.rc_crosscheck.compare import HERE
from surfing.tile.trace import payload_sha256, read_raw

STYLES = {
    "distributed": ("Distributed RC", "#253653", "none"),
    "composed": ("Composed C only", "#009088", "5 4"),
    "flat": ("Flat Magic C only", "#c15416", "none"),
}


def read_windows(view, folder):
    raw = folder/"trace.raw"
    report = json.loads((HERE/"tt640"/(view+".json")).read_text())
    if payload_sha256(raw) != report["samples_sha256"]:
        raise ValueError(f"changed {view} payload")
    time, volts = read_raw(raw, report["source"]["stop_ps"])
    reset = list(map(max, volts["n139"], volts["t139"]))
    assist = volts["f100" if view == "distributed" else "p0_1_l5"]
    return time, reset, assist


def label(x, y, text, size=14, anchor="start", weight=400, color="#253653"):
    print(f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" '
          f'font-weight="{weight}" text-anchor="{anchor}">{text}</text>')


def line(x1, y1, x2, y2, color="#d9e1ea", width=1, dash="none"):
    print(f'<path d="M{x1},{y1} L{x2},{y2}" fill="none" stroke="{color}" '
          f'stroke-width="{width}" stroke-dasharray="{dash}"/>')


def panel(traces, index, x, title, start, end, ticks, levels, threshold):
    width, height, top = 397, 208, 104
    left, right = x, x+width
    bottom = top+height

    def point(t, v):
        return (round(x+width*(t-start)/(end-start), 2),
                round(bottom-height*(v-levels[0])/(levels[-1]-levels[0]), 2))

    label(left, top-17, title, 17, weight=600)
    print(f'<clipPath id="panel{index}"><rect x="{left}" y="{top}" '
          f'width="{width}" height="{height}"/></clipPath>')
    for value in levels:
        _, y = point(start, value)
        line(left, y, right, y)
        label(left-10, y+5, f"{value:.2f}", anchor="end")
    for t in ticks:
        xx, _ = point(t, 0)
        label(xx, bottom+23, t, anchor="middle")
        line(xx, top, xx, bottom)
    _, ref = point(start, threshold)
    line(left, ref, right, ref, "#993356", 1.6, "4 3")
    label(left-10, ref+5, threshold, weight=700, color="#993356", anchor="end")
    print(f'<g clip-path="url(#panel{index})">')
    for view, rows in traces.items():
        _, color, dash = STYLES[view]
        pairs = (point(t, v) for t, v in zip(rows[0], rows[index]) if start-6 < t < end+6)
        points = " ".join(f"{x},{y}" for x, y in pairs)
        print(f'<polyline points="{points}" stroke="{color}" stroke-width="3" '
              f'stroke-dasharray="{dash}" stroke-linejoin="round" fill="none"/>')
    print('</g>')


def render(traces):
    print('<svg xmlns="http://www.w3.org/2000/svg" width="970" height="382" '
          'viewBox="0 0 970 382" font-family="DejaVu Sans, sans-serif">')
    print('<title>Pack134 at 640 ps TT. Reset fails in all three views. '
          'The third assist pulse barely reaches 1.62 V with flat Magic.</title>')
    print('<rect width="100%" height="100%" fill="#ffffff"/>')
    for x, (name, color, dash) in zip((70, 290, 520), STYLES.values()):
        line(x, 30, x+33, 30, color, 3, dash)
        label(x+43, 35, name, 15)
    line(755, 30, 788, 30, "#993356", 1.6, "4 3")
    label(798, 35, "10% or 90% limit", 15, color="#993356")
    panel(traces, 1, 64, "Pair 139  ·  Fourth reset gap (V)", 3160, 3400,
          (3160, 3220, 3280, 3340, 3400), (0, .4, .8, 1.2), .18)
    panel(traces, 2, 545, "f100  ·  Third assist pulse (V)", 2020, 2180,
          (2020, 2060, 2100, 2140, 2180), (1.40, 1.50, 1.68, 1.76), 1.62)
    label(485, 368, "Time from start of transient (ps)", 15, "middle")
    print("</svg>")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for view in STYLES:
        parser.add_argument(view, type=Path)
    args = vars(parser.parse_args())
    render({view:read_windows(view, folder) for view, folder in args.items()})
