"""Draw the assist, keeper and inverter on shared strips in integer nanometres."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
DEST = HERE.parents[1]/"build/surfing/dense"
LAYOUT = HERE.parent/"layout"
sys.path.insert(0, str(LAYOUT))

from cells import GATES, HEIGHT
from raised import Raised


class Dense(Raised):
    def finish_inputs(self):
        """Extend the two higher data pads to leave room for metal 3 landings."""
        self.offset = 0
        for pin, (x, y) in self.pins.copy().items():
            if y in (1830, 2330):
                target = {1830: 1900, 2330: 2580}[y]
                self.rect("m2", x-140, y-190, x+140, target+190)
                self.labels[pin] = "m2", x, target
                self.pins[pin] = x, target

    def direct(self, names, width):
        # One grounded source for a one-input buffer or two parallel terms
        # on the early-zero rail of AND. The last diffusion is a drain.
        end = 920 + len(names)*460
        self.rect("ndiff", 920, 360, end, 360+width)
        for x in range(920, end+1, 460):
            supply = x == end-460
            self.diffusion("n", x, width, supply)
            if not supply:
                self.wire("li", x, 520, x, 1690)
        for i, name in enumerate(names):
            x = 1150 + i*460
            y = 2140 if i == 0 else 2680
            self.gate(x, 360, y)
            self.poly_contact(x, y)
            track = 540+i*680
            self.wire("m1", x, y, x, track)
            self.via(x, track)
            self.pin(name, x, track)
        return end

    def drive(self, f, output, keep, matrix=False):
        # At f+1150, the NMOS devices share the output diffusion, and
        # the PMOS devices share VDD. Widen the pitch across the width step.
        for kind, m1, m2 in (("n", 800, 1000), ("p", keep, 2000)):
            edge, sign = (360, 1) if kind == "n" else (HEIGHT-360, -1)
            for x0, x1, w in ((560, 1150, m1), (1150, 1730, m2)):
                y = edge + sign*w
                self.rect(kind+"diff", f+x0, min(edge, y), f+x1, max(edge, y))
            self.diffusion(kind, f+560, m1)
            self.diffusion(kind, f+1150, min(m1, m2), kind == "p")
            self.diffusion(kind, f+1730, m2, kind == "n")
        for dx, y in ((780, 2600), (1490, 2040)):
            self.gate(f+dx, 360, HEIGHT-360)
            self.poly_contact(f+dx, y)
        # Cross over the data-dependent drain with VDD in local interconnect.
        self.wire("li", f+560, 520, f+560, 1770)
        self.wire("li", f+560, 1770, f+1130, 1770)
        self.wire("li", f+1130, 1770, f+1130, 4800)
        self.wire("li", f-920 if matrix else 920, 1690, f+200, 1690)
        self.wire("li", f+200, 1690, f+200, 3150)
        self.wire("li", f+200, 3150, f+560, 3150)
        self.wire("li", f+560, 3150, f+560, 4920)
        self.contact(f+200, 2040)
        self.wire("m1", f+200, 2040, f+1490, 2040)

        fast = 2660 if matrix else 3180
        self.wire("m1", f+780, 2600, f+780, fast, 130)
        self.via(f+780, fast)
        if "fast" in self.pins:
            self.wire("m2", self.pins["fast"][0]-self.offset, fast, f+780, fast)
        else:
            self.wire("m2", f+690, fast, f+780, fast)
            self.pin("fast", f+690, fast)

        self.wire("li", f+1150, 880, f+1150, 1300)
        self.contact(f+1150, 1300)
        self.wire("m1", f+1150, 1300, f+1900, 1300)
        self.wire("m1", f+1900, 1300, f+1900, 4520)
        self.wire("m1", f+1730, 4520, f+1900, 4520)
        self.contact(f+1730, 4520)
        self.via(f+1730, 4520)
        self.wire("m2", f+1610, 4520, f+1730, 4520)
        self.pin(output, f+1610, 4520)


def compact(name, keep=1400, buf=None, early=None):
    if name == "sxor3":
        return parity(keep)
    rails = GATES[name]
    direct = {"yt": ("at",), "yf": ("af",)} if name == "sbuf" and buf else {}
    if name == "sand" and early:
        direct = {"yf": ("af", "bf")}
    sites = sum(len(direct[out]) if out in direct else 2*len(pairs)
                for pairs, out in zip(rails, ("yt", "yf")))
    c = Dense(name, 5520+460*sites)
    c.tap(345)
    for pairs, output in zip(rails, ("yt", "yf")):
        nets = [pairs] if name == "smaj" else rails
        inputs = sorted({pin for stack in nets for pair in stack for pin in pair})
        if output in direct:
            f = c.direct(direct[output], buf if name == "sbuf" else early)
        else:
            c.evaluation(pairs, dict(zip(inputs, (540, 1220, 1830, 2330))))
            f = 920+920*len(pairs)
        c.drive(f, output, keep)
        c.offset += f+1380
    c.finish_inputs()
    return c


def parity(keep):
    pitch = 4600
    c = Dense("sxor3", 10120)
    c.tap(345)
    f = 3220
    # The five-gate strip shares ground, V, U, the dynamic drain, the other
    # U and V. The two U nets cross the rail boundary below the output.
    for i, (control, output) in enumerate((("cf", "yt"), ("ct", "yf"))):
        c.offset = i*pitch
        c.rect("ndiff", 920, 360, f, 1860)
        c.diffusion("n", 920, 1500, True, 3)
        c.diffusion("n", 1380, 1500, limit=3)
        c.diffusion("n", f, 1500, limit=3)
        c.wire("li", 1380, 390, f, 390)
        for x in (1840, 2300, 2760):
            high = 1600 if x == 2300 else 1240
            for y in range(880, high+1, 360):
                c.pad("ndc", x, y)
                c.pad("li", x, y, 85, 165)
            c.wire("li", x, 880, x, high)
        left, right = (1840, 2760) if not i else (2760, 1840)
        c.contact(left, 890)
        c.contact(right, 890)
        c.wire("m1", left, 890, left, 470)
        tracks = ((control, 3190), ("bf", 1340), ("at", 1755),
                  ("af", 2170), ("bt", 3680))
        for j, (name, track) in enumerate(tracks):
            x = 1150 + 460*j
            y = 2140 if j % 2 == 0 else 2680
            c.gate(x, 360, y)
            c.poly_contact(x, y)
            c.wire("m1", x, y, x, track, 130 if abs(y-track) < 500 else 85)
            c.via(x, track)
            if i and name != control:
                c.wire("m2", x-pitch, track, x, track)
            if name == control or i == int(name in ("af", "bf")):
                c.pin(name, x, track)
        c.drive(f, output, keep, matrix=True)
        c.rect("pdiff", 920, 4660, 1610, 5080)
        c.diffusion("p", 920, 420)
        c.diffusion("p", 1610, 420, True)
        c.gate(1265, 4280, 5080)
        c.pad("poly", 1265, 4280, 135, 165)
        c.pad("pc", 1265, 4280)
        c.wire("li", 920, 4920, 920, 4090)
        c.contact(920, 4090)
        c.contact(f+560, 4090)
        c.wire("m1", 920, 4090, f+560, 4090)
        gate = 4550 if i else 4900
        c.wire("li", 1265, 4200, 1265, gate)
        c.contact(1265, gate)
        c.via(1265, gate)
    c.offset = 0
    c.via(f+560, 4090)
    c.wire("m2", f+560, 4090, 5380, 4090)
    c.wire("m2", 5380, 4090, 5380, 4550)
    c.wire("m2", 5380, 4550, pitch+1265, 4550)
    c.wire("m1", pitch+2200, 4090, pitch+2200, 4900)
    c.via(pitch+2200, 4900)
    c.wire("m2", 1265, 4950, pitch+2200, 4950)
    c.wire("m1", 1840, 470, pitch+2760, 470)
    c.wire("m1", 2760, 890, pitch+1840, 890)
    return c
