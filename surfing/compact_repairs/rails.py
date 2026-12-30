#!/usr/bin/env python3
"""Draw gate 140's reflected false-rail routes from the two audited DEF files."""

import argparse
from collections import defaultdict
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_repairs.compare import GATE_140 as NETS, compare, segments
from surfing.grouping.group import Placement
from surfing.pre_rc.estimate import predict

PLACES = ("Upper left", "Upper right", "Lower left", "Lower right")
INK = "#162d43"
GRAY = "#455e72"
BLUE = "#24558b"
TEAL = "#006d5e"
ORANGE = "#b24012"


def normalize(quadrant, driver, point):
    """Undo the quadrant reflections about the driver. Return local micrometres."""
    dx, dy = point[0]-driver[0], point[1]-driver[1]
    return (-dx if quadrant % 2 else dx)/1000, (-dy if quadrant >= 2 else dy)/1000


def measurements(source, revised):
    report = compare(source, revised)
    layout = Placement(source)
    forecast = predict(source)["rc"]
    pins, estimate = None, None
    for i, net in enumerate(NETS):
        row = forecast[net]
        origin = layout.pin(row["driver"])
        local = [normalize(i, origin, layout.pin(pin)) for pin in row["sinks"]]
        values = tuple(row[k] for k in ("length_um", "cap_ff", "max_res_ohm"))
        if i and (local != pins or values != estimate):
            raise ValueError("copies do not share the same reflected pin locations and estimate")
        pins, estimate = local, values
    result = []
    for name, trial in (("original", source), ("revised", revised)):
        routes = defaultdict(list)
        for key, a, b in segments((trial/"routed.def").read_text()):
            if key in NETS:
                i = NETS.index(key)
                origin = layout.pin(forecast[key]["driver"])
                routes[key].append((normalize(i, origin, a), normalize(i, origin, b)))
        rc = report[name]["wires"]
        row = []
        for key in NETS:
            length = round(sum(abs(x-u)+abs(y-v) for (x,y),(u,v) in routes[key]), 3)
            if not length or length != rc[key]["length_um"]:
                raise ValueError(f"projected route length differs from DEF for {key}")
            row.append((routes[key], length, rc[key]["cap_ff"], rc[key]["max_res_ohm"]))
        result.append(row)
    changed = [key for key in NETS if key in report["guides"]["changed"]]
    return pins, estimate, result, changed


def figure(pins, estimate, rows, changed):
    span, cap, res = estimate
    items = ['<svg xmlns="http://www.w3.org/2000/svg" width="1360" height="844" '
             'viewBox="0 0 1360 844" role="img" aria-labelledby="title desc">',
             '<title id="title">Four matched placements, eight measured wire paths</title>',
             '<desc id="desc">Gate 140 false rails before and after guide repair. '
             'Each plot uses the same scale and pin locations after reflection. '
             'The first two original routes detour far to the left.</desc>',
             '<rect width="1360" height="844" fill="white"/>',
             '<g font-family="DejaVu Sans, sans-serif" fill="#162d43">']

    def label(x, y, text, size, color=INK, bold=False, anchor="start"):
        weight = 700 if bold else 400
        items.append(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" '
                     f'fill="{color}" text-anchor="{anchor}">{text}</text>')

    def line(x, y, u, v, color, width=1):
        items.append(f'<path d="M{x:g} {y:g}L{u:g} {v:g}" stroke="{color}" stroke-width="{width}"/>')

    def pin(x, y, driver):
        shape = (f'rect x="{x-6:g}" y="{y-6:g}" width="12" height="12"' if driver
                 else f'circle cx="{x:g}" cy="{y:g}" r="5.7"')
        items.append(f'<{shape} fill="{INK}" stroke="white" stroke-width="1.6"/>')

    label(44, 45, "Four copies of gate 140 have the same pin geometry", 29, bold=True)
    label(44, 81, f"Placement estimate for each false rail · {span:.2f} µm pin span"
          f"     ·     {cap:.2f} fF     ·     {res:.2f} Ω", 20, BLUE, True)
    label(44, 116, "The plots undo the tile reflections to align all drivers at (0, 0). Each grid square is 10 µm.", 17, GRAY)
    pin(1081, 110, True)
    label(1096, 116, "Driver", 17)
    pin(1201, 110, False)
    label(1216, 116, "Load", 17)
    line(44, 139, 1319, 139, "#cad6de")
    for i, net in enumerate(NETS):
        label(200+326*i, 171, f"{net}   ·   {PLACES[i]}", 19, bold=True, anchor="middle")

    for j, row in enumerate(rows):
        top, color = ((224, ORANGE), (524, TEAL))[j]
        label(44, top-18, ("Original route", "After guide repair")[j], 19, color, True)
        if j:
            label(267, top-18, "Guides changed on " + " and ".join(changed)
                  + " in this set. Detailed routing ran again on every net.", 16, GRAY)
        for i, (paths, length, c, r) in enumerate(row):
            left = 50+326*i
            scale = 3.75
            bottom = top+50*scale
            def xy(x,y):
                if not (-55 <= x <= 25 and -12 <= y <= 38):
                    raise ValueError("wire exceeds common axis bounds")
                return left+(x+55)*scale, top+(38-y)*scale

            items.append(f'<rect x="{left}" y="{top}" width="300" height="187.5" fill="#f7fafc"/>')
            for value in range(-50, 21, 10):
                x, _ = xy(value,0)
                line(x, top, x, bottom, "#a6bacb" if value == 0 else "#dce5ec")
                if not value % 20:
                    label(x, bottom+18, value, 13, GRAY, anchor="middle")
            for value in range(-10,31,10):
                _, y = xy(0,value)
                line(left, y, left+300, y, "#a6bacb" if value == 0 else "#dce5ec")
                if not i:
                    label(left-10, y+5, value, 13, GRAY, anchor="end")
            d = []
            for a, b in paths:
                x, y = xy(*a)
                u, v = xy(*b)
                d.append(f"M{x:.3f} {y:.3f}L{u:.3f} {v:.3f}")
            items.append(f'<path stroke="{color}" stroke-width="3.7" stroke-linecap="round" '
                         f'fill="none" d="{" ".join(d)}"/>')
            pin(*xy(0,0), True)
            for p in pins:
                pin(*xy(*p), False)
            label(left+150, bottom+47, f"{c:.2f} fF · {r:.2f} Ω · {length:.2f} µm",
                  16, color, True, "middle")
    line(44, 778, 1319, 778, "#cad6de")
    label(44, 804, "Each plot reports total wire capacitance, maximum driver-to-load resistance and routed centreline length.", 16, GRAY)
    label(44, 829, "Lengths come from DEF. OpenRCX loads include full incident coupling and exclude pin capacitance.", 16, GRAY)
    return "\n".join([*items, "</g>", "</svg>", ""])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("revised", type=Path)
    args = parser.parse_args()
    print(figure(*measurements(args.source, args.revised)), end="")
