"""Extend selected M2 access pads onto the 0.68 µm metal 3 routing grid."""

from cells import GATES, surfing


def routed(name):
    c = surfing(name)
    c.offset = 0
    if name not in {"sxor", "smaj"}:
        return c
    if name == "sxor":
        # Move the long BT strap clear of the enlarged BF landing.
        old = ("m2", 1525, 1875, 10435, 2045)
        c.rects.remove(old)
        c.wire("m2", 1610, 2140, 10350, 2140)
        c.rect("m2", 10210, 1960, 10490, 2225)
    for net, (x, y) in c.pins.copy().items():
        if y > 1960:
            continue
        target = 340 + (y//490-1)*680
        c.rect("m2", x-140, min(y, target)-190, x+140, max(y, target)+190)
        c.labels[net] = "m2", x, target
        c.pins[net] = x, target
    return c
