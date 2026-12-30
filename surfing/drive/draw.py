"""Draw parallel output fingers and the folded buffer input for SKY130A."""
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
sys.path.insert(0, str(SURF.parent))
from surfing.layout.cells import Cell, GATES, HEIGHT

BUILD = SURF.parent / "build/surfing/drive/draw"


class Sized(Cell):
    def diffusion(self, kind, x, width, supply=False, limit=10, **kwargs):
        # Both outer drains of the buffer connect to g. Ground the center
        # diffusion so the two 1.5 um fingers evaluate in parallel.
        if self.buffer and kind == "n" and x == 920:
            super().diffusion(kind, 1380, width, True, 3)
            supply, limit = False, 4
        super().diffusion(kind, x, width, supply, limit, **kwargs)

    def extend(self, f, copies):
        # The driver drain runs over the row in metal 2. Its gate arrives
        # from the existing dynamic drain bus below it on metal 1.
        x = f+5750
        for kind, width, low, high in (("n", 1000, 360, 1360), ("p", 2000, 3080, 5080)):
            self.rect(kind+"diff", x, low, x+460*copies, high)
            for i in range(copies+1):
                self.diffusion(kind, x+i*460, width, i % 2 == 0)
        for i in range(copies):
            self.gate(x+230+i*460, 360, 5080)
        self.rect("poly", x-135, 1995, x+460*copies-155, 2325)
        self.poly_contact(x, 2160)
        self.wire("m1", x, 2160, x, 4010)
        self.wire("m1", f+1955, 4010, x, 4010)
        for i in range(1, copies+1, 2):
            d = x+460*i
            self.wire("li", d, 520, d, HEIGHT-520)
            self.contact(d, 4520)
            self.via(d, 4520)
            self.wire("m2", f+1610, 4520, d, 4520)
        if self.buffer:
            # Split the 2.4 um reset into the original 1.5 and another 0.9.
            r = x+460*copies+690
            self.rect("pdiff", r, 4180, r+460, 5080)
            self.diffusion("p", r, 900)
            self.diffusion("p", r+460, 900, True)
            self.gate(r+230, 3250, 5080)
            self.poly_contact(r+230, 3250)
            self.via(r+230, 3250)
            self.wire("m2", f+5060, 3250, r+230, 3250)
            self.wire("li", r, 4010, r, 4920)
            self.contact(r, 4010)
            self.wire("m1", x, 4010, r, 4010)


def draw(op, tier):
    rails = GATES[op]
    extra = 920 + 460*(tier-1) + (1380 if op == "sbuf" else 0)
    steps = [6440+920*len(pairs)+extra for pairs in rails]
    cell = Sized(f"{op}_x{tier}", sum(steps))
    cell.buffer = op == "sbuf"
    for pairs, output, step in zip(rails, ["yt", "yf"], steps, strict=True):
        cell.tap(345)
        nets = [pairs] if op == "smaj" else rails
        inputs = sorted({pin for stack in nets for pair in stack for pin in pair})
        tracks = {key: 490+490*n for n, key in enumerate(inputs)}
        cell.evaluation(pairs, tracks)
        f = 920+920*len(pairs)
        cell.drive(f, output)
        cell.extend(f, tier-1)
        cell.offset += step
    return cell
