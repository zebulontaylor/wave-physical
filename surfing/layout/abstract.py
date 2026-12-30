"""LEF access windows over the drawn met2 patches and power strips."""

from cells import HEIGHT


def collect(boxes, target):
    """Move each touching M2 segment to the same pin, including its via landings."""
    group = {target}
    while True:
        found = {(x0, y0, x1, y1) for x0, y0, x1, y1 in boxes
                 if any(x0 < r and x1 > l and y0 < t and y1 > b for l, b, r, t in group)}
        if not found:
            return sorted(group)
        boxes.difference_update(found)
        group.update(found)


def rect(box):
    return "      RECT " + " ".join(f"{i/1000:.3f}" for i in box) + " ;"


def macro(c):
    lines = [f"MACRO {c.name}", "  CLASS CORE ;", "  ORIGIN 0 0 ;",
             f"  SIZE {c.width/1000:.3f} BY {HEIGHT/1000:.3f} ;",
             "  SYMMETRY X Y ;", "  SITE unithddbl ;"]
    metal = {layer: {tuple(b) for l, *b in c.rects if l == layer}
             for layer in ("m1", "m2")}
    for name, (layer, x, y) in c.labels.items():
        use = {"vss": "GROUND", "vdd": "POWER"}.get(name, "SIGNAL")
        if use == "SIGNAL":
            output = name in ("y", "yt", "yf", "out", "q") or (
                c.name.startswith("surf_tx") and name not in ("d", "launch"))
            direction = "OUTPUT" if output else "INPUT"
            box = (x-140, y-190, x+140, y+190)
        else:
            direction = "INOUT"
            box = (0, y-170, c.width, y+170)
        shapes = collect(metal[layer], box)
        if not all(c.labels[n][0] != layer or n == name or
                   not any(l <= xx <= r and b <= yy <= t for l, b, r, t in shapes)
                   for n, (_, xx, yy) in c.labels.items()):
            raise ValueError(f"{c.name}.{name} shorts another pin")
        lines.extend([f"  PIN {name}", f"    DIRECTION {direction} ;",
                      f"    USE {use} ;", "    PORT", f"      LAYER met{layer[1]} ;",
                      *(rect(b) for b in shapes), "    END", f"  END {name}"])
    lines.extend(["  OBS", "    LAYER li1 ;", rect((0, 0, c.width, HEIGHT))])
    for layer, boxes in metal.items():
        if boxes:
            lines.append(f"    LAYER met{layer[1]} ;")
            lines.extend(rect(box) for box in sorted(boxes))
    lines.extend(["  END", f"END {c.name}", ""])
    return "\n".join(lines)


def lef(cells):
    return "VERSION 5.8 ;\n" + "".join(macro(c) for c in cells) + "END LIBRARY\n"
