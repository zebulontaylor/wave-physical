"""Draw the two relay active layers at the same magnification."""

from generate import DEST, HEIGHT, drawings
from cells import surfing

LAYERS = (("NMOS diffusion", "#34a6a0", {"ndiff"}),
          ("PMOS diffusion", "#639be1", {"pdiff"}),
          ("Body tap", "#e0b441", {"nsd", "psd"}),
          ("Polysilicon", "#d04d4a", {"poly"}),
          ("Contact", "#17364b", {"psc", "nsc", "ndc", "pdc", "pc"}))


def drawing():
    items = ['<svg xmlns="http://www.w3.org/2000/svg" role="img" viewBox="0 0 1200 570">',
             '<title>SKY130A dual-rail pulse buffers at equal scale</title>',
             '<desc>The feedback circuit occupies 32 sites. Reset from the timing pulse and shared '
             'diffusion reduce this to 11 sites. Interconnect is hidden.</desc>',
             '<rect width="1200" height="570" fill="white"/>',
             '<g font-family="DejaVu Sans, sans-serif" fill="#17364b" font-size="18">',
             '<text x="32" y="44" font-weight="bold" font-size="29">Dual-rail pulse buffer</text>',
             '<text x="32" y="76">One 5.44 µm row at equal scale. Metal and local interconnect are hidden.</text>']
    for x, c, title, devices in ((32, surfing("sbuf"), "Feedback reset", 26),
                                  (890, drawings("inset")[0], "Timing reset", 10)):
        items += [f'<text x="{x}" y="125" font-weight="bold" font-size="22">{title}</text>',
                  f'<text x="{x}" y="152">{c.width//460} sites · {devices} FETs · {c.width*HEIGHT/1e6:.2f} µm²</text>',
                  f'<g transform="translate({x},470) scale(.054,-.054)">',
                  f'<rect width="{c.width}" height="{HEIGHT}" fill="#f1f5fa" stroke="#8397ac" stroke-width="18"/>']
        for _, color, layers in LAYERS:
            paths = [f"M{l} {b}h{r-l}v{t-b}h{l-r}z" for layer,l,b,r,t in c.rects if layer in layers]
            items.append(f'<path d="{"".join(paths)}" fill="{color}"/>')
        items += ['</g>', f'<text x="{x+c.width*.027:.2f}" y="498" text-anchor="middle">{c.width/1000:.2f} µm</text>']
    for i, (label, color, _) in enumerate(LAYERS):
        x = 32+235*i
        items += [f'<rect x="{x}" y="532" width="18" height="18" fill="{color}"/>',
                  f'<text x="{x+28}" y="548">{label}</text>']
    return "\n".join(items+["</g></svg>", ""])


if __name__ == "__main__":
    DEST.mkdir(parents=True, exist_ok=True)
    (DEST/"sbuf.svg").write_text(drawing())
