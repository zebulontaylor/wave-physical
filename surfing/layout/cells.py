"""SKY130A pulse-gate geometry. All coordinates are integer nanometres."""

from pathlib import Path

BUILD = Path(__file__).resolve().parents[2] / "build/surfing/layout"
HEIGHT = 5440
GATES = {
    "surf": [[("a", "b")]],
    "sbuf": [[("at", "at")], [("af", "af")]],
    "sand": [[("at", "bt")], [("af", "bf"), ("af", "bt"), ("at", "bf")]],
    "sxor": [[("af", "bt"), ("at", "bf")], [("af", "bf"), ("at", "bt")]],
    "smaj": [[("at", "bt"), ("bt", "ct"), ("ct", "at")],
             [("af", "bf"), ("bf", "cf"), ("cf", "af")]],
}


class Cell:
    def __init__(self, name, width, well=2660):
        self.name = name
        self.width = width
        self.rects = []
        self.labels = {}
        self.pins = {}
        self.offset = 0
        self.rect("nwell", 0, well, self.width, HEIGHT)
        for pin, y in (("vss", 0), ("vdd", HEIGHT)):
            self.rect("m1", 0, y - 170, self.width, y + 170)
            self.label(pin, "m1", 200, y)

    def rect(self, layer, x0, y0, x1, y1):
        assert x0 < x1 and y0 < y1
        assert all(i % 5 == 0 for i in (x0, y0, x1, y1))
        self.rects.append((layer, x0+self.offset, y0, x1+self.offset, y1))

    def label(self, name, layer, x, y):
        assert name not in self.labels
        self.labels[name] = (layer, x+self.offset, y)

    def pad(self, layer, x, y, dx=85, dy=85):
        self.rect(layer, x-dx, y-dy, x+dx, y+dy)

    def wire(self, layer, x0, y0, x1, y1, r=85):
        assert x0 == x1 or y0 == y1
        self.rect(layer, min(x0, x1)-r, min(y0, y1)-r,
                  max(x0, x1)+r, max(y0, y1)+r)

    def contact(self, x, y):
        self.pad("li", x, y, 85, 165)
        self.pad("m1", x, y, 145, 145)
        self.pad("mcon", x, y)

    def via(self, x, y):
        self.pad("m1", x, y, 130, 160)
        self.pad("m2", x, y, 160, 130)
        self.pad("v1", x, y, 130, 130)

    def pin(self, name, x, y):
        self.pad("m2", x, y, 140, 190)
        self.pins[name] = (x+self.offset, y)
        self.label(name, "m2", x, y)

    def gate(self, x, y0, y1):
        self.rect("poly", x-75, y0-130, x+75, y1+130)

    def poly_contact(self, x, y):
        self.pad("poly", x, y, 135, 165)
        self.pad("pc", x, y)
        self.contact(x, y)

    def tap(self, x):
        for kind, y, power in (("p", 720, 0), ("n", HEIGHT-720, HEIGHT)):
            self.pad(kind+"sd", x, y, 145, 215)
            self.pad(kind+"sc", x, y)
            self.wire("li", x, power, x, y+80 if power == 0 else y-80)
            self.contact(x, power)

    def diffusion(self, kind, x, width, supply=False, limit=10, skip=0):
        end = 0 if kind == "n" else HEIGHT
        step = 1 if kind == "n" else -1
        y = end + step*360
        edge = y + step*width
        self.rect(kind+"diff", x-145, min(y, edge), x+145, max(y, edge))
        count = min(limit, (width-290)//360+1)
        first = y+step*(160+360*skip)
        count -= skip
        last = first + step*360*(count-1)
        self.wire("li", x, first-80*step, x, last+80*step)
        for i in range(count):
            self.pad(kind+"dc", x, first+step*i*360)
        if supply:
            self.wire("li", x, first, x, end)
            self.contact(x, end)

    def evaluation(self, pairs, tracks, footer=False):
        # Reverse alternate stacks to share the bottom diffusion between
        # neighbours, keeping the last dynamic drain next to the driver.
        for i, (a, b) in enumerate(pairs):
            x = 920 + i*920 + 460*footer
            reverse = (len(pairs)-i) % 2
            self.rect("ndiff", x, 360, x+920, 1860)
            if footer and i == 0:
                self.rect("ndiff", x-100, 360, x, 1860)
            self.diffusion("n", x, 1100 if footer and i == 0 else 1500, reverse and not footer, 3 if reverse else 4,
                           skip=int(footer and not reverse))
            for gate, net in zip((x+230, x+690), (b, a) if reverse else (a, b)):
                y = 2140 if gate == x+230 else 2680
                self.gate(gate, 360, y)
                self.poly_contact(gate, y)
                track = tracks[net]
                self.wire("m1", gate, track, gate, y)
                self.via(gate, track)
                if net in self.pins:
                    self.wire("m2", self.pins[net][0]-self.offset, track, gate, track)
                else:
                    self.pin(net, gate, track)
        self.diffusion("n", x+920, 1500, skip=int(footer))

    def inverter_pair(self, x, wn1, wn2, pc1, pc2):
        for kind, m, end, sign in (("n", 1, 360, 1), ("p", 2, HEIGHT-360, -1)):
            for l, r, width in ((x, x+690, wn1*m), (x+690, x+1380, wn2*m)):
                y = end + sign*width
                self.rect(kind+"diff", l, min(end, y), r, max(end, y))
            self.diffusion(kind, x, m*wn1)
            self.diffusion(kind, x+690, m*wn2, True)
            self.diffusion(kind, x+1380, m*wn2)
        for dx, pc in ((345, pc1), (1035, pc2)):
            self.gate(x+dx, 360, HEIGHT-360)
            self.poly_contact(x+dx, pc)
        for dx in (0, 1380):
            self.wire("li", x+dx, 520, x+dx, HEIGHT-520)

    def drive(self, f, output, bus=4010):
        # One reset, keeper and assist device, then four inverters.
        self.rect("pdiff", f-920, 3580, f-460, 5080)
        self.diffusion("p", f-920, 1500)
        self.diffusion("p", f-460, 1500, True)
        self.gate(f-690, 3250, 5080)
        self.poly_contact(f-690, 3250)
        self.rect("pdiff", f+575, 4660, f+1035, 5080)
        self.rect("ndiff", f+575, 360, f+1610, 1160)
        for kind, width in (("n", 800), ("p", 420)):
            self.diffusion(kind, f+575, width)
        self.diffusion("p", f+1035, 420)
        self.wire("li", f+575, 520, f+575, HEIGHT)
        self.contact(f+575, HEIGHT)
        self.gate(f+920, 360, 3840)
        self.gate(f+805, 3840, 5080)
        self.rect("poly", f+730, 3700, f+995, 3970)
        self.poly_contact(f+920, 2560)
        self.via(f+920, 2560)
        if "fast" in self.pins:
            self.wire("m2", self.pins["fast"][0]-self.offset, 2560, f+920, 2560)
        else:
            self.wire("m2", f+690, 2560, f+920, 2560)
            self.pin("fast", f+690, 2560)
        self.inverter_pair(f+1610, 1000, 550, 2560, 1940)
        self.inverter_pair(f+3680, 550, 550, 2480, 1940)
        # The dynamic drain reaches the output inverter through metal 1.
        self.wire("li", 345, 1690, f, 1690)
        self.contact(345, 1690)
        self.wire("m1", 345, 1690, 345, bus)
        self.wire("m1", 345, bus, f+1955, bus)
        self.wire("m1", f+1955, bus, f+1955, 2560)
        for x in (f-920, f+1035):
            self.wire("li", x, bus, x, 4920)
            self.contact(x, bus)

        for x, xend, y in ((1610, 2645, 1940), (2990, 4025, 2480), (3680, 4715, 1940)):
            self.contact(f+x, y)
            self.wire("m1", f+x, y, f+xend, y)
        self.contact(f+1610, 4520)
        self.via(f+1610, 4520)
        self.pin(output, f+1610, 4520)
        self.contact(f+5060, 3250)
        self.via(f+5060, 3250)
        self.via(f-690, 3250)
        self.wire("m2", f-690, 3250, f+5060, 3250)

    def script(self):
        lines = ["scalegrid 1 2", f"load {self.name}", "drc off"]
        for layer, *box in self.rects:
            pos = " ".join(f"{i}nm" for i in box)
            lines.extend((f"box values {pos}", f"paint {layer}"))
        for name, (layer, x, y) in self.labels.items():
            lines.extend((f"box values {x}nm {y}nm {x}nm {y}nm",
                          f"label {name} center {layer}"))
        lines.extend((f"save {self.name}", f"gds write {self.name}.gds"))
        return "\n".join(lines) + "\n" + checks()


def checks():
    return "\n".join(("drc style drc(full)", "drc on", "select top cell",
                      "drc check", "drc catchup", "drc count total",
                      'puts [drc listall why]', "extract all", "ext2spice lvs",
                      "ext2spice scale off", "ext2spice cthresh 0", "ext2spice",
                      "quit -noprompt", ""))


def surfing(name):
    footer = name == "smaj_footer"
    rails = GATES["smaj" if footer else name]
    cell = Cell(name, sum(6440+460*footer+920*len(pairs) for pairs in rails))
    for pairs, output in zip(rails, ["y"] if name == "surf" else ["yt", "yf"]):
        cell.tap(325 if footer else 345)
        nets = [pairs] if name.startswith("smaj") else rails
        inputs = sorted({pin for stack in nets for pair in stack for pin in pair})
        tracks = {key: 490+490*n for n, key in enumerate(inputs)}
        if footer:
            # Join both bottom drains below the uncontacted stack nodes.
            cell.diffusion("n", 900, 1100, True)
            cell.rect("ndiff", 900, 360, 1380, 1460)
            cell.gate(1115, 360, 2140)
            cell.poly_contact(1115, 2140)
            cell.wire("li", 1115, 2140, 1115, HEIGHT)
            cell.contact(1115, HEIGHT)
            cell.wire("li", 1380, 390, 3220, 390)
        cell.evaluation(pairs, tracks, footer)
        cell.drive(920+460*footer+920*len(pairs), output)
        cell.offset += 6440+460*footer+920*len(pairs)
    return cell
