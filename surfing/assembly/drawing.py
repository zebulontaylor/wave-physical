"""Create an overview from the same placements and routed segments as the mask build."""

from collections import defaultdict
import re

from geometry import read, masters, ROUTE, DESIGN, HD, TOP

CELLS = {
    "Arithmetic": ("#196A8E", ("sand","sxor","smaj","sxor3")),
    "Relay": ("#56ADA6", ("sbuf",)),
    "Timing": ("#735CA7", ("inv_", "surf_tap")),
    "I/O": ("#CA693D", ("surf_tx", "surf_rx")),
    "Proxy": ("#DFBB54", ("pad",)),
}
WIRES = {"met2":"#86CEE8", "met3":"#F2AD6D", "met4":"#9DD5AA", "met5":"#CE95EE",
         "Supply":"#53687D"}


def image():
    wires = []
    parts,ports,nets,_ = read(wires=wires)
    sizes,_ = masters((ROUTE/"cells.lef").read_text())
    w,h = map(int,re.search(r"DIEAREA \( 0 0 \) \( (\d+) (\d+) \)",(ROUTE/"routed.def").read_text()).groups())
    mixed = any(part[0].startswith(HD) for part in parts.values())
    palette = CELLS | ({"HD cells":("#84543C",(HD,))} if mixed else {})
    lines = ({"li1":"#A3ADA5","met1":"#F2E99B"} if mixed else {}) | WIRES
    side = 700
    title = "2×2 tile layout" if DESIGN=="tile" else "Dot product layout"
    if DESIGN=="padfree":
        title = "Dot product without padding capacitors"
    if mixed:
        title = "Registered 2×2 tile" if DESIGN=="tile" else "Registered dot product"
    if DESIGN=="compiled":
        title = f"Registered layout · {TOP}" if mixed else f"Compiled layout · {TOP}"
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" role="img" viewBox="0 0 1500 920">',
           f'<title>{title} cell placement and routed wires</title>' if DESIGN=="compiled" else
           '<title>Dot product cell placement and routed wires</title>',
           '<rect width="1500" height="920" fill="white"/>',
           '<g font-family="DejaVu Sans,sans-serif" fill="#17344A">',
           f'<text x="32" y="44" font-size="30" font-weight="bold">{title}</text>',
           f'<text x="1466" y="43" text-anchor="end" font-size="22">SKY130A · {w/1000:g} × {h/1000:g} µm</text>']
    groups = defaultdict(list)
    for name,(master,x,y,_) in parts.items():
        group, = (label for label,(_,starts) in palette.items() if master.startswith(starts))
        width,height = sizes[master]
        groups[group].append(f"M{x} {y}h{width}v{height}h{-width}z")
    tracks = defaultdict(list)
    for net,layer,x,y,r,t in wires:
        key = "Supply" if net in ("VDD","VSS") else layer
        tracks[key].append(f"M{x} {y}h{r-x}v{t-y}h{x-r}z")
    for left,title,bg in ((32,"Placed cells","#EFF4F6"),(768,"Signal and power routes","#102635")):
        scale = side/max(w,h)
        origin = left if w>=h else round(left+(side-scale*w)/2)
        bottom = 820 if h>=w else round(820-(side-scale*h)/2)
        svg += [f'<text x="{left}" y="95" font-size="22" font-weight="bold">{title}</text>',
                f'<g transform="translate({origin},{bottom}) scale({scale},-{scale})">',
                f'<rect width="{w}" height="{h}" fill="{bg}"/>']
        if left == 32:
            for name,(color,_) in palette.items():
                svg.append(f'<path d="{"".join(groups[name])}" fill="{color}" stroke="white" stroke-width="115"/>')
            legend = [(key,v[0]) for key,v in palette.items() if groups[key]]
        else:
            for key in ["Supply"]+[key for key in lines if key!="Supply"]:
                svg.append(f'<path d="{"".join(tracks[key])}" fill="{lines[key]}"/>')
            legend = list(lines.items())
        svg.append('</g>')
        for index,(name,color) in enumerate(legend):
            x = left+index*(min(142,700//len(legend)) if mixed else 142)
            svg += [f'<rect x="{x}" y="847" width="16" height="16" fill="{color}"/>',
                    f'<text x="{x+22}" y="861" font-size="17">{name}</text>']
    svg += [f'<text x="32" y="900" font-size="17">{len(parts)} placements, including {len(groups["Proxy"])} capacitor placeholders.</text>',
            f'<text x="768" y="900" font-size="17">{len(wires):,} routed segments. Via cuts and local wiring are hidden.</text>',
            '</g></svg>']
    return "\n".join(svg)+"\n"
