"""Register a cut through four copies of the SKY130 compact dot product."""

from screen import PREFIX

# The last adder of each high column forms a carry chain. Moving one
# full adder past the cut replaces its two outputs with its three inputs.
CHAIN = ("add8_0", "add7_2", "add6_6", "add5_9", "add4_11")
CUTS = {width: CHAIN[:width - 10] for width in range(12, 16)}
CUTS[19] = CHAIN + ("add3_11", "add4_10", "add5_8", "add6_5")
CUTS[22] = CUTS[19] + ("add3_10", "add5_7", "add7_1")


def insert_cut(tile, midpoint_bits):
    """Share one new Q across every second-stage load of a crossing bit."""
    supported = [4 * w for w in CUTS]
    if type(midpoint_bits) is not int or midpoint_bits not in supported:
        raise ValueError(f"expected a tile midpoint of {supported} bits")
    width = midpoint_bits // 4
    cells, nets = tile["cells"], tile["netnames"]
    outputs = set(tile["ports"]["sums"]["bits"])
    second = set()
    drivers = {}
    for name, cell in cells.items():
        pins = cell["connections"]
        adder = cell.get("attributes", {}).get("hdlname", "").partition(" ")[0]
        if adder in CUTS[width] or ("Q" in pins and pins["Q"][0] in outputs):
            second.add(name)
        for pin, (bit,) in pins.items():
            if cell["port_directions"][pin] == "output":
                drivers[bit] = name

    crossing = {}
    for name, cell in cells.items():
        for pin, (bit,) in cell["connections"].items():
            if cell["port_directions"][pin] == "input" and bit in drivers:
                if drivers[bit] in second and name not in second:
                    raise ValueError(f"reverse crossing into {name}/{pin}")
                if drivers[bit] not in second and name in second:
                    crossing.setdefault(bit, []).append((name, pin))
    if len(crossing) != midpoint_bits:
        raise ValueError(f"expected {midpoint_bits} crossing bits, got {len(crossing)}")

    last = max(b for net in nets.values() for b in net["bits"])
    for index, d in enumerate(sorted(crossing), 1):
        q = last + index
        name = f"mid_{index}"
        cells[name] = dict(hide_name=0, type=PREFIX + "dfxtp_1", parameters={}, attributes={},
                           port_directions=dict(CLK="input", D="input", Q="output"),
                           connections=dict(CLK=tile["ports"]["clk"]["bits"], D=[d], Q=[q]))
        nets[name + "_q"] = dict(hide_name=0, bits=[q], attributes={})
        for inst, pin in crossing[d]:
            cells[inst]["connections"][pin] = [q]
    return dict(width_per_dot=width, second_stage_adders=list(CUTS[width]))
