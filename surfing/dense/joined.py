"""Start the evaluation network on the output inverter's ground diffusion."""

from compact import Dense, GATES, HEIGHT


class Joined(Dense):
    fast_y = 2660

    def output(self, name, keep, matrix=False):
        for kind, first, second in (("n", 800, 1000), ("p", keep, 2000)):
            edge, sign = (360, 1) if kind == "n" else (HEIGHT-360, -1)
            for x0, x1, w in ((560, 1150, first), (1150, 1730, second)):
                y = edge + sign*w
                self.rect(kind+"diff", x0, min(edge, y), x1, max(edge, y))
            self.diffusion(kind, 560, first)
            self.diffusion(kind, 1150, first, kind == "p")
            self.diffusion(kind, 1730, second, kind == "n")
        for dx, pc, y in ((780, 620, 2600), (1490, 1320, 2040)):
            self.gate(dx, 360, HEIGHT-360)
            self.rect("poly", pc, y-165, dx+75, y+165)
            self.poly_contact(pc, y)

        self.wire("li", 560, 520, 560, 1770)
        self.wire("li", 560, 1770, 970, 1770)
        self.wire("li", 970, 1770, 970, 4300)
        self.rect("li", 885, 3360, 1235, 4920)
        self.wire("li", 1320, 1690, 1320, 2040)
        self.wire("li", 200, 2160, 200, 3150)
        self.wire("li", 200, 3150, 560, 3150)
        self.wire("li", 560, 3150, 560, 4920)
        self.contact(200, 2160)
        self.wire("m1", 200, 2040, 1320, 2040)

        fast = self.fast_y if matrix else 3180
        self.wire("m1", 620, 2600, 620, fast, 130)
        self.via(620, fast)
        if "fast" in self.pins:
            self.wire("m2", self.pins["fast"][0]-self.offset, fast, 620, fast)
        else:
            self.wire("m2", 620, fast, 690, fast)
            self.pin("fast", 690, fast)

        self.wire("li", 1150, 880, 1150, 1260)
        self.contact(1150, 1260)
        self.wire("m1", 1150, 1260, 1700, 1260)
        self.wire("m1", 1700, 1260, 1700, 4520)
        self.contact(1730, 4520)
        self.via(1730, 4520)
        self.wire("m2", 1610, 4520, 1730, 4520)
        self.pin(name, 1610, 4520)

    def inputs(self, pairs, tracks, direct):
        # Even-numbered two-device stacks run from ground to drain, odd
        # ones return from drain to ground. Adjacent stacks share the end.
        width = 1000 if direct else 1500
        pitch = 460 if direct else 920
        seq = direct or [name for i, pair in enumerate(pairs)
                         for name in (pair if i % 2 else reversed(pair))]
        # The first gate uses the source at x=1730 from output().
        end = 1840+460*len(seq)
        self.rect("ndiff", 1730, 360, end, 360+width)
        self.wire("li", 1320, 1690, end, 1690)
        for i, x in enumerate(range(1840+pitch, end+1, pitch)):
            self.diffusion("n", x, width, bool(i % 2), 3 if i % 2 else 4)
            if not i % 2:
                self.wire("li", x, 520, x, 1690)
        for i, pin in enumerate(seq):
            x = 2070+460*i
            y = 2140 if not i % 2 else 2680
            target = tracks[pin]
            self.gate(x, 360, y)
            self.poly_contact(x, y)
            self.wire("m1", x, y, x, target, 130 if abs(y-target) < 500 else 85)
            self.via(x, target)
            if pin in self.pins:
                self.wire("m2", self.pins[pin][0]-self.offset, target, x, target)
            else:
                self.pin(pin, x, target)
        return end


class Inset(Joined):
    # Recover one site by putting the substrate tap above a short device and
    # the well tap over the evaluation gates. Keep pins on the routing grid.
    fast_y = 2760

    def bodies(self):
        for kind, x, y, rail in (("p", 315, 1650, 0),
                                 ("n", 3915 if self.name == "sxor3" else 2415, 4720, HEIGHT)):
            self.pad(kind+"sd", x, y, 145, 215)
            self.pad(kind+"sc", x, y)
            self.wire("li", x, rail, x, y+80 if rail == 0 else y-80)
            self.contact(x, rail)

    def pin(self, name, x, y):
        self.wire("m2", x-115, y, x, y)
        super().pin(name, x-115, y)


def joined(name, inset=False):
    if name == "sxor3":
        return matrix(1200, inset)
    rails = GATES[name]
    directs = {"yt": ("at",), "yf": ("af",)} if name == "sbuf" else {}
    if name == "sand":
        directs = {"yf": ("af", "bf")}
    sites = sum(len(directs[out]) if out in directs else 2*len(pairs)
                for pairs, out in zip(rails, ("yt", "yf")))
    if inset:
        c = Inset(name, 4140+460*sites)
        c.bodies()
        c.offset = 115
    else:
        c = Joined(name, 4600+460*sites)
        c.tap(345)
        c.offset = 460
    for pairs, out in zip(rails, ("yt", "yf")):
        nets = [pairs] if name == "smaj" else rails
        inputs = sorted({pin for stack in nets for pair in stack for pin in pair})
        c.output(out, 1200)
        c.offset += c.inputs(pairs, dict(zip(inputs, (540, 1220, 1830, 2330))), directs.get(out))
    c.finish_inputs()
    return c


def matrix(keep, inset):
    if inset:
        c = Inset("sxor3", 8740)
        c.bodies()
    else:
        c = Joined("sxor3", 9200)
        c.tap(345)
    start = 115 if inset else 460
    pitch = 4140
    for i, (control, output) in enumerate((("cf", "yt"), ("ct", "yf"))):
        c.offset = start+i*pitch
        c.output(output, keep, matrix=True)
        c.rect("ndiff", 1730, 360, 4140, 1860)
        for x in (2300, 4140):
            c.diffusion("n", x, 1500, limit=3)
        c.wire("li", 2300, 390, 4140, 390)
        for x in (2760, 3220, 3680):
            high = 1600 if x == 3220 else 1240
            for y in range(880, high+1, 360):
                c.pad("ndc", x, y)
                c.pad("li", x, y, 85, 165)
            c.wire("li", x, 880, x, high)
        c.wire("li", 1320, 1690, 3220, 1690)
        left, right = (2760, 3680) if not i else (3680, 2760)
        c.contact(left, 890)
        c.contact(right, 890)
        c.wire("m1", left, 890, left, 470)
        tracks = ((control, 3190), ("bf", 1340), ("at", 1805 if inset else 1755),
                  ("af", 2270 if inset else 2170), ("bt", 3680))
        for j, (name, track) in enumerate(tracks):
            x = 2070 + 460*j
            y = 2140 if j % 2 == 0 else 2680
            c.gate(x, 360, y)
            c.poly_contact(x, y)
            c.wire("m1", x, y, x, track, 130 if abs(y-track) < 500 else 85)
            c.via(x, track)
            if i and name != control:
                c.wire("m2", x-pitch, track, x, track)
            if name == control or i == int(name in ("af", "bf")):
                c.pin(name, x, track)
        c.rect("pdiff", 2300, 4660, 3220, 5080)
        c.diffusion("p", 2300, 420)
        c.diffusion("p", 3220, 420, True)
        c.gate(2760, 4280, 5080)
        c.pad("poly", 2760, 4280, 135, 165)
        c.pad("pc", 2760, 4280)
        c.wire("li", 2300, 4920, 2300, 4095)
        for x in (2300, 560):
            c.contact(x, 4900)
        c.wire("m1", 560, 4930, 2300, 4930)
        gate = 4460 if i else 4900
        c.wire("li", 2760, 4200, 2760, gate)
        c.contact(2760, gate)
        c.via(2760, gate)
    # The two cross-coupled keeper gates use opposite sides of the output pin.
    c.offset = start
    c.contact(2300, 4095)
    c.via(2300, 4095)
    c.wire("m2", 2300, 4095, pitch+2760, 4095)
    c.wire("m2", pitch+2760, 4095, pitch+2760, 4460)
    c.via(pitch+560, 4900)
    c.wire("m2", 2760, 4950, pitch+560, 4950)
    c.wire("m1", 2760, 470, pitch+3680, 470)
    c.wire("m1", 3680, 890, pitch+2760, 890)
    c.offset = 0
    return c
