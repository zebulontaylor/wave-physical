"""Generate the static input, receiver, pulse shaper and inverter layouts."""

from cells import HEIGHT, Cell

INVERTERS = {"inv_070": 700, "inv_080": 800, "inv": 950, "inv_230": 2300,
             "tree_inv": 2400}
SUPPORT = ("inv", "tree_inv", "surf_tap", "surf_tx", "surf_rx")


class Static(Cell):
    def __init__(self, name, sites):
        super().__init__(name, sites*460, well=2450)
        self.tap(345)
        self.terminals = {}

    def terminal(self, name, x, y):
        self.terminals.setdefault(name, []).append((x, y))

    def inverter(self, x, wn, a, y, wp=None):
        # Split wide drivers into parallel fingers sharing one drain.
        count = 2 if wn > 1200 else 1
        wp = (wp if wp is not None else 2*wn)//count
        wn //= count
        for kind, width, y0, y1 in (("n", wn, 360, 360+wn), ("p", wp, 5080-wp, 5080)):
            self.rect(kind+"diff", x, y0, x+460*count, y1)
            for i in range(count+1):
                self.diffusion(kind, x+460*i, width, supply=i != 1)
        for i in range(count):
            self.gate(x+230+460*i, 360, 5080)
        self.rect("poly", x-135, 1995, x+460*count-155, 2325)
        self.poly_contact(x, 2160)
        self.terminal(a, x, 2160)
        self.wire("li", x+460, 520, x+460, HEIGHT-520)
        self.terminal(y, x+460, None)

    def nand(self, x, wn, wp, inputs, y):
        n = len(inputs)
        self.rect("ndiff", x, 360, x+460*n, 360+wn)
        self.rect("pdiff", x, 5080-wp, x+460*n, 5080)
        for i, net in enumerate(reversed(inputs)):
            gate = x + 230 + i*460
            pc = 2140 if i % 2 == 0 else 2680
            self.gate(gate, 360, 5080)
            self.poly_contact(gate, pc)
            self.terminal(net, gate, pc)
        # Metal 1 joins the parallel pull-ups to the end of the NMOS stack.
        out = x + 460*n + 230
        self.diffusion("n", x, wn, True)
        self.diffusion("n", x+460*n, wn)
        self.wire("li", x+460*n, 520, x+460*n, 960)
        self.contact(x+460*n, 960)
        self.wire("m1", x+460*n, 960, out, 960)
        for i in range(n+1):
            d = x + 460*i
            self.diffusion("p", d, wp, supply=i % 2 == 0)
            if i % 2:
                self.contact(d, 4300)
                self.wire("li", d, 4300, d, 4920)
                self.wire("m1", d, 4300, out, 4300)
        self.wire("m1", out, 960, out, 4300)
        self.terminal(y, out, 2160)

    def connect(self, tracks, ports):
        for net, terminals in self.terminals.items():
            track = tracks[net]
            xs = []
            for x, y in terminals:
                if y is None:
                    self.contact(x, track)
                else:
                    self.wire("m1", x, y, x, track, 130 if abs(y-track) < 500 else 85)
                self.via(x, track)
                xs.append(x)
            if net in ports:
                x = ports[net]
                self.pin(net, x, track)
                xs.append(x)
            self.wire("m2", min(xs), track, max(xs), track)


def static(name):
    if name in INVERTERS:
        c = Static(name, 5 if INVERTERS[name] > 1200 else 4)
        c.inverter(920, INVERTERS[name], "in", "out")
        c.connect({"in": 2160, "out": 4520}, {"in": 690, "out": 1610})
    elif name == "surf_tap":
        c = Static(name, 9)
        c.nand(920, 1300, 1300, ("a", "b"), "g")
        c.inverter(2530, 2400, "g", "y")
        c.connect(dict(a=1490, b=3650, g=2570, y=4520),
                  dict(a=1610, b=1150, y=2990))
    elif name in ("surf_tx", "surf_tx2", "surf_tx4"):
        copies, width, sites = {"surf_tx": (1, 1600, 18), "surf_tx2": (2, 1250, 25),
                                "surf_tx4": (4, 950, 32)}[name]
        c = Static(name, sites)
        c.inverter(920, 550, "d", "db")
        c.nand(2070, 1350, 1150, ("launch", "d"), "tb")
        c.nand(3680, 1350, 1150, ("launch", "db"), "fb")
        tracks = dict(d=1490, launch=2030, db=2570, tb=3110, fb=3650)
        pins = dict(d=690, launch=2530)
        pitch = 1610 if width > 1200 else 1150
        for i in range(copies*2):
            x = 5290 + pitch*i
            pin = ("one", "zero")[i] if copies == 1 else "tf"[i % 2]+str(i//2)
            c.inverter(x, width, "tb" if i % 2 == 0 else "fb", pin)
            tracks[pin] = 4520
            pins[pin] = x+460 if x % 460 else x+690
        c.connect(tracks, pins)
    elif name in ("surf_rx", "surf_rx_sense", "surf_rx_sense2"):
        c = Static(name, 20)
        for x, pin, output in ((920, "one", "setb"), (2070, "zero", "resetb"),
                               (3220, "clear", "clearb")):
            if name == "surf_rx_sense2" and pin != "clear":
                c.inverter(x, 1200, pin, output, wp=450)
            elif name == "surf_rx_sense" and pin != "clear":
                c.inverter(x, 950, pin, output, wp=700)
            else:
                c.inverter(x, 550, pin, output)
        c.nand(4370, 1000, 1000, ("setb", "qb"), "qint")
        c.nand(5980, 1400, 1000, ("resetb", "clearb", "qint"), "qb")
        c.inverter(8050, 1000, "qb", "q")
        c.connect(dict(one=850, zero=850, clear=850, setb=1490, resetb=2030,
                       clearb=2570, qint=3110, qb=3650, q=4520),
                  dict(one=690, zero=2070, clear=2990, q=8510))
    else:
        raise ValueError(name)
    return c

BOOST = tuple(f"{name}_{n}x" for name in ("surf_tap", "tree_inv") for n in (2, 3))


def strapped(name):
    """Abut equal drivers and join only their external terminals on M2."""
    gate, suffix = name.rsplit("_", 1)
    copies = int(suffix[0])
    child = static(gate)
    c = Cell(name, child.width*copies, well=2450)
    for i in range(copies):
        c.offset = i*child.width
        for layer, x0, y0, x1, y1 in child.rects:
            if layer == "nwell" or (layer == "m1" and x0 == 0):
                continue
            c.rect(layer, x0, y0, x1, y1)
    c.offset = 0
    for pin, (x, y) in child.pins.items():
        c.wire("m2", x, y, x+(copies-1)*child.width, y)
        c.pins[pin] = (x, y)
        c.label(pin, "m2", x, y)
    return c
