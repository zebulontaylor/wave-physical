"""Propagate both edges around an enabled ring to a periodic slew solution."""

NAND, EN, INV = "nand2_1.A", "nand2_1.B", "clkinv_2.A"
DELAY, CLOCK = "dlygate4sd3_1.A", "clkdlybuf4s25_1.A"
A, B = "and2_1.A", "and2_1.B"
CELLS = ("nand2_1", "clkinv_2", "clkinv_4", "dlygate4sd3_1", "clkbuf_4", "diode_2",
         "clkdlybuf4s25_1", "nor2_1", "and2_1")
PATHS = {
    "held": [CLOCK] + [B] * 10,
    "fixed": [DELAY] + [A] * 5 + [B] + [INV] * 4,
}


def traverse(chain, edge, slew):
    elapsed = 0
    for stage in chain:
        edge, slew, delay = stage(edge, slew)
        elapsed += delay
    return edge, slew, elapsed


def widths(lib, path, wire_ff=1.0, caps=None):
    """Return gated high, low, rise slew and fall slew in ps."""
    def cap(net, default=wire_ff):
        return default if caps is None else caps[net]

    # The stop latch and the raw driver both watch the NAND output.
    chain = [lib.stage(pin, [sink], cap(f"n{i}" if i < len(path) else "feedback"))
             for i, (pin, sink) in enumerate(zip(path, [*path[1:], NAND]), 1)]
    chain.append(lib.stage(NAND, [path[0], INV, EN, EN], cap("ring")))
    s0 = 100
    for _ in range(12):
        e1, s1, low = traverse(chain, 0, s0)
        e2, s2, high = traverse(chain, e1, s1)
        if (e1, e2) != (1, 0):
            raise ValueError("ring needs odd inversion count")
        if abs(s2 - s0) < 1e-6:
            break
        s0 = s2
    else:
        raise ValueError("slew did not converge")
    # Match clock/oscillator/source.py with pass and enable held high.
    driver = [lib.stage(INV, [INV, NAND, "clkbuf_4.A"], 3.3314 + cap("raw", 0)),
              lib.stage(NAND, ["clkinv_4.A"], cap("masked")),
              lib.stage("clkinv_4.A", ["clkbuf_4.A", "diode_2.DIODE"], 35.7554 + cap("gated", 0))]
    _, rise, dr = traverse(driver, 0, s0)
    _, fall, df = traverse(driver, 1, s1)
    return low + df - dr, high + dr - df, rise, fall
