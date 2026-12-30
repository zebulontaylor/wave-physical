"""Parity matrix and shared evaluation footer layouts."""

from cells import Cell


def parity(keeper=False):
    # Each five-gate diffusion strip visits ground, V, U, G, the other U,
    # then V again. Join the two U nets across strips on metal 1.
    c = Cell("sxor3_keep" if keeper else "sxor3", 17480)
    f = 3220
    for i, (control, output) in enumerate((("cf", "yt"), ("ct", "yf"))):
        c.offset = i*8740
        c.tap(345)
        c.rect("ndiff", 920, 360, f, 1860)
        c.diffusion("n", 920, 1500, True, 3)
        c.diffusion("n", 1380, 1500, limit=3)
        c.diffusion("n", f, 1500, limit=3)
        c.wire("li", 1380, 390, f, 390)
        for x in (1840, 2300, 2760):
            for y in (880, 1240, 1600) if x == 2300 else (880, 1240):
                c.pad("ndc", x, y)
                c.pad("li", x, y, 85, 165)
            c.wire("li", x, 880, x, 1240 if x != 2300 else 1600)
        left = 1840 if i == 0 else 2760
        right = 2760 if i == 0 else 1840
        c.contact(left, 850)
        c.contact(right, 850)
        c.wire("m1", left, 850, left, 410)
        tracks = ((control, 3190), ("bf", 1300), ("at", 1715),
                  ("af", 2130), ("bt", 3680))
        for j, (name, track) in enumerate(tracks):
            x = 1150 + 460*j
            y = 2140 if j % 2 == 0 else 2680
            c.gate(x, 360, y)
            c.poly_contact(x, y)
            c.wire("m1", x, y, x, track, 130 if abs(y-track) < 500 else 85)
            c.via(x, track)
            if name in c.pins:
                c.wire("m2", x-8740, track, x, track)
            else:
                c.pin(name, x, track)
        c.drive(f, output, bus=4130)
        if keeper:
            c.rect("pdiff", 920, 4660, 1610, 5080)
            c.diffusion("p", 920, 420)
            c.diffusion("p", 1610, 420, True)
            c.gate(1265, 4280, 5080)
            c.pad("poly", 1265, 4280, 135, 165)
            c.pad("pc", 1265, 4280)
            c.wire("li", 920, 4920, 920, 4130)
            c.contact(920, 4130)
            gate = 4700 if i else 4950
            c.wire("li", 1265, 4200, 1265, gate)
            c.contact(1265, gate)
            c.via(1265, gate)
    c.offset = 0
    if keeper:
        # Carry one dynamic drain over the boundary on M2, the other under
        # that wire on M1 before it returns to the opposite keeper gate.
        c.wire("m1", 5175, 4130, 5550, 4130)
        c.via(5550, 4100)
        c.wire("m2", 5550, 4100, 10005, 4100)
        c.wire("m2", 10005, 4100, 10005, 4700)
        c.wire("m1", 9085, 4130, 9085, 4950)
        c.via(9085, 4950)
        c.wire("m2", 1265, 4950, 9085, 4950)
    c.wire("m1", 1840, 410, 8740+2760, 410)
    c.wire("m1", 2760, 850, 8740+1840, 850)
    return c
