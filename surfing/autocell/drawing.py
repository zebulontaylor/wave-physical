"""Render the placed devices and routed shapes in the same coordinate frame."""

from html import escape

from draw import HEIGHT


DEVICE = (
    ("N active", "#15877f", ("ndiff",)),
    ("P active", "#6588c6", ("pdiff",)),
    ("Body tap", "#e2ad44", ("psd", "nsd")),
    ("Poly", "#cb5048", ("poly",)),
    ("Contact", "#183446", ("ndc", "pdc", "pc", "psc", "nsc")),
)
METAL = (
    ("Local", "#aab6bf", ("li",)),
    ("Metal 1", "#34649a", ("m1",)),
    ("Metal 2", "#e09530", ("m2",)),
    ("Via 1", "#183446", ("v1",)),
)


def drawing(cell, placement, stats):
    """Return an SVG overview. Labels mark signal pad centres, without pin extents."""
    scale = min(.067, 648/cell.width)
    w, h = cell.width*scale, HEIGHT*scale
    sheet = 1380
    bottom = 184+h
    fingers = [p for row in placement.rows.values() for p in row]
    labels = [("Transistor rows", f"{len(fingers)} transistors · "
               f"{sum(p.share_left for p in fingers)} shared diffusions"),
              ("Signal routing", f"{len(cell.pins)} signal pins · "
               f"{stats['via_count']} vias between metal 1 and metal 2")]
    view = [f'<svg xmlns="http://www.w3.org/2000/svg" role="img" viewBox="0 0 {sheet} {bottom+78:.1f}">',
            f'<title>{escape(cell.name)} placement and routes</title>',
            '<rect width="100%" height="100%" fill="white"/>',
            '<g font-family="DejaVu Sans, sans-serif" fill="#183446">',
            f'<text x="32" y="46" font-size="31" font-weight="bold">{escape(cell.name)}</text>',
            f'<text x="{sheet-32}" y="44" text-anchor="end" font-size="22">SKY130A · '
            f'{cell.width//460} sites · {cell.width/1000:.2f} × {HEIGHT/1000:.2f} µm · '
            f'{cell.width*HEIGHT/1e6:.2f} µm²</text>',
            f'<path d="M32 68 H{sheet-32}" stroke="#d9e1e7" stroke-width="2"/>']
    for i, palette in enumerate((DEVICE, METAL)):
        margin = 32 + i*(sheet//2)
        left = margin+(648-w)/2
        title, subtitle = labels[i]
        view += [f'<text x="{margin}" y="108" font-size="23" font-weight="bold">{title}</text>',
                 f'<text x="{margin}" y="137" font-size="18">{subtitle}</text>',
                 f'<g transform="translate({left:.2f},{bottom:.2f}) scale({scale},-{scale})">',
                 f'<rect width="{cell.width}" height="{HEIGHT}" fill="#f1f5f8" stroke="#afbeca" '
                 'stroke-width="14"/>']
        for _, color, layers in palette:
            boxes = [f"M{x} {y}h{u-x}v{v-y}h{x-u}z"
                     for layer,x,y,u,v in cell.rects if layer in layers]
            view.append(f'<path fill="{color}" d="{"".join(boxes)}"/>')
        view.append('</g>')
        for j, (name, color, _) in enumerate(palette):
            x = margin+j*650//len(palette)
            view += [f'<rect x="{x}" y="{bottom+39:.1f}" width="16" height="16" fill="{color}"/>',
                     f'<text x="{x+24}" y="{bottom+53:.1f}" font-size="17">{name}</text>']
    font = min(16, int(340*scale))
    for name, (x, y) in sorted(cell.pins.items()):
        tag = min(.82*font*len(name)+12, scale*1220)
        view += [f'<g transform="translate({left+x*scale:.2f},{bottom-y*scale:.2f})">',
                 f'<rect x="{-tag/2:.1f}" y="{-font*.84:.1f}" width="{tag:.1f}" height="{font*1.68:.1f}" '
                 'rx="5" fill="#183446" stroke="white" stroke-width="1.6"/>',
                 f'<text y="{font*.34:.1f}" text-anchor="middle" fill="white" font-weight="bold" '
                 f'font-size="{min(font,(tag-5)/len(name)/.80):.1f}">{escape(name)}</text></g>']
    return "\n".join([*view, "</g></svg>", ""])
