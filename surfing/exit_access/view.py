"""Draw one pin that regains a straight M3 exit after the pin search."""

from argparse import ArgumentParser
from bisect import bisect_left
from copy import deepcopy
from pathlib import Path
from xml.sax.saxutils import escape

from surfing.exit_access.survey import (HERE, Placement, _geometry, parse, signals,
                                        stripe_centres)
from surfing.exit_access.tracks import M4, VIA_TO_STRIPE, VIA_TO_PIN, limits


def example(layout,alternate,stripes):
    """Select the improved pin nearest the centre of its own power stripe."""
    points = [signals(item) for item in (layout,alternate)]
    edges = [{name:(left,right) for name,_,left,right in limits(p)} for p in points]
    choices = []
    for key,(x,y,_) in points[0].items():
        instance,pin = key.split(":")
        x0,y0,_ = layout.instances[instance]
        w,h,_ = layout.lef[layout.kind(instance)]
        if x!=points[1][key][0] or y==points[1][key][1]:
            continue
        columns = list(range(x0-x0%M4+M4//2,x0+w,M4))
        columns = [u for u in columns if x0<u]
        usable = [u for u in columns if min(abs(s-u) for s in stripes)>=VIA_TO_STRIPE]
        i = bisect_left(usable,x)
        if i==0 or i==len(usable):
            continue
        west,east = usable[i-1:i+1]
        valid = []
        for edge in edges:
            left,right = edge[key]
            valid.append([u for u,clear in ((west,left is None or west-left>=VIA_TO_PIN),
                                           (east,right is None or right-east>=VIA_TO_PIN)) if clear])
        if not valid[0] and valid[1]:
            delta,centre = min((abs(s-x),s) for s in stripes)
            choices.append((delta,key,centre,columns,usable,valid[1][0]))
    if not choices:
        raise ValueError("No improved pin with vertical tracks on both sides inside a cell")
    return min(choices)


def draw(route):
    before = Placement(route)
    after = deepcopy(before)
    after.lef.update(_geometry((HERE/"stagger.lef").read_text()))
    stripes = stripe_centres(parse((route/"placed.def").read_text(),"")[2])
    _,key,centre,columns,usable,target = example(before,after,stripes)
    name,pin = key.split(":")
    x0,y0,_ = before.instances[name]
    w,h,_ = before.lef[before.kind(name)]
    scale = min(516/w,420/h)
    rows = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1180 615" role="img">',
            '<title>Metal 3 access from the same arithmetic cell on two placements of its pins</title>',
            '<rect width="1180" height="615" fill="white"/>',
            '<g font-family="DejaVu Sans,sans-serif" fill="#17344A">',
            f'<text x="36" y="40" font-size="26" font-weight="bold">Metal 3 exit from {escape(key)}</text>',
            f'<text x="1144" y="40" text-anchor="end" font-size="20">{escape(before.kind(name))} · {w/1000:g} × {h/1000:g} µm</text>']
    for moved,layout in enumerate((before,after)):
        ox = 42 + 580*moved
        title = "Staggered pins · clear track" if moved else "Original pins · both directions blocked"
        color = "#056B59" if moved else "#A33617"
        rows.append(f'<text x="{ox}" y="85" font-size="21" fill="{color}">{title}</text>')
        def px(u):
            return round(ox+(u-x0)*scale,2)
        def py(v):
            return round(525-(v-y0)*scale,2)
        def line(a,b,c,d,stroke,weight=2):
            rows.append(f'<path d="M{px(a)} {py(b)} L{px(c)} {py(d)}" stroke="{stroke}" stroke-width="{weight}"/>')
        rows.append(f'<rect x="{ox}" y="{py(y0+h)}" width="{w*scale}" height="{h*scale}" fill="#F1F6F9"/>')
        line(centre,y0,centre,y0+h,"#BFCCD5",1600*scale)
        for u in columns:
            if u in usable:
                line(u,y0,u,y0+h,"#57A798",3)
        for v in range(y0+340,y0+h,680):
            line(x0,v,x0+w,v,"#A3B6C6",1)
        x,y = layout.pin(key)
        if moved:
            line(x,y,target,y,color,8)
            rows.append(f'<circle cx="{px(target)}" cy="{py(y)}" r="9" fill="{color}"/>')
        else:
            for u in (max(v for v in usable if v<x),min(v for v in usable if v>x)):
                line(x,y,u,y,color,3)
        for pad in layout.lef[layout.kind(name)][2]:
            u,v = layout.pin(name+":"+pad)
            fill = color if pad==pin else "#30516A"
            rows += [f'<rect x="{px(u)-20}" y="{py(v)-13}" width="40" height="26" rx="4" fill="{fill}"/>',
                     f'<text x="{px(u)}" y="{py(v)+5}" text-anchor="middle" font-size="15" fill="white">{escape(pad)}</text>']
    rows.extend(['<path d="M43 565h42" stroke="#BFCCD5" stroke-width="16"/>',
                 '<text x="100" y="571" font-size="18">M4 power stripe</text>',
                 '<path d="M347 565h42" stroke="#57A798" stroke-width="4"/>',
                 '<text x="404" y="571" font-size="18">Available M4 tracks</text>',
                 '<path d="M672 565h42" stroke="#A3B6C6" stroke-width="2"/>',
                 '<text x="729" y="571" font-size="18">M3 tracks</text>',
                 '<text x="1135" y="571" text-anchor="end" font-size="17">Pin labels enlarged</text>',
                 '</g></svg>'])
    return "\n".join(rows)+"\n"


if __name__=="__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("route",type=Path)
    parser.add_argument("out",type=Path)
    args = parser.parse_args()
    args.out.write_text(draw(args.route))
