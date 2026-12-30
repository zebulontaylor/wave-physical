"""Draw the legal rows of the compacted folded dot, before signal routing."""

import argparse
from collections import Counter
from html import escape
import json
from math import ceil, sqrt
from pathlib import Path

from surfing.factor_graph.physical import read_repacked
from surfing.pack_rows.place import compact, floorplan
from surfing.wires.build import SITE


def minimum_square(cell_um2, core_um):
    """Match the folded cut2 site utilization on a whole-micrometer grid."""
    control = Path(__file__).resolve().parents[1]/"compact_route/folded/dot4_folded.json"
    limit = json.loads(control.read_text())["utilization"]
    for edge in range(ceil(sqrt(cell_um2)), int(core_um)+1):
        rows = floorplan(1000*edge)
        if cell_um2 <= limit*len(rows)*int(rows[0][3])*SITE:
            return 1000*edge
    raise ValueError("density exceeds the reference even at the seed width")


def draw(path, edge_nm):
    graph = json.loads((path/"graph.json").read_text())
    if graph["topology"] != "folded":
        raise ValueError("expected the folded dot with 25 relays")
    layout = read_repacked(path, graph)
    if edge_nm is None:
        edge_nm = minimum_square(graph["cell_area_um2"], graph["core_um"])
    compact(layout, edge_nm)
    x0, y0, _, sites, dx = layout.rows[0]
    width, height = int(dx)*int(sites), len(layout.rows)*5440
    scale = 960/max(width, height)
    utilization = graph["cell_area_um2"]*1e6/(width*height)
    labels = ("Launch", "AND", "Majority", "Parity", "Relay", "Timing", "Receiver")
    palette = ("#B55019", "#28699E", "#0C857D", "#7851A5", "#E5AF34", "#3C465E", "#AB3361")
    kinds = dict(surf_tx2=0, sand=1, smaj=2, sxor=3, sxor3=3, sbuf=4, surf_rx=6)
    boxes, counts = [], Counter()
    for name, (x, y, _) in sorted(layout.instances.items()):
        kind = layout.kind(name)
        i = kinds.get(kind, 5)
        counts[i] += 1
        w, h = layout.lef[kind][:2]
        left, top = (x-int(x0))*scale+36, (height-y+int(y0)-h)*scale+138
        title = escape(f"{name} · {kind} · {w/1000:.2f} × {h/1000:.2f} µm")
        boxes.append(f'<rect x="{left:.2f}" y="{top:.2f}" width="{w*scale:.2f}" '
                     f'height="{h*scale:.2f}" fill="{palette[i]}"><title>{title}</title></rect>')
    caption = (f'{len(boxes)} cells · {len(layout.rows)} rows × {sites} sites · '
               f'{width*height/1e6:,.2f} µm² of rows · {utilization:.2%} occupied')
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1032 {height*scale+172:.2f}" '
        'font-family="DejaVu Sans, sans-serif" fill="#192A40">',
        '<title>Four-product dot with folded arithmetic, before routing</title>',
        '<rect width="100%" height="100%" fill="white"/>',
        '<text x="36" y="39" font-size="24" font-weight="bold">Folded arithmetic · pre-route placement</text>',
        f'<text x="36" y="69" font-size="17">{caption}</text>',
    ]
    for i, (x, label) in enumerate(zip((36, 179, 294, 449, 580, 710, 849), labels, strict=True)):
        lines += [f'<rect x="{x}" y="96" width="16" height="16" fill="{palette[i]}"/>',
                  f'<text x="{x+23}" y="110" font-size="15">{label} ({counts[i]})</text>']
    lines += [f'<rect x="36" y="138" width="{width*scale:.2f}" height="{height*scale:.2f}" fill="#EDF1F6"/>',
              '<g stroke="white" stroke-width="1.15">', *boxes, '</g>', '</svg>']
    return "\n".join(lines)+"\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--edge-nm", type=int)
    args = parser.parse_args()
    print(draw(args.path, args.edge_nm), end="")
