"""Combinational SKY130HD reduction for four unsigned nibble products."""


def _reduction():
    cells = []
    depth = {f"{port}{i}": 0 for port in "ab" for i in range(16)}

    def gate(kind, **pins):
        name = f"reduce_{len(cells)}"
        net = name + "_x"
        depth[net] = 1 + max(depth[wire] for wire in pins.values())
        pins["Y" if kind in ("a22oi", "inv") else "X"] = net
        cells.append(dict(name=name, type=kind + "_1", pins=pins))
        return net

    def add(a, b, c=None):
        # Put the latest input on the second XOR to keep the sum path short.
        pair = gate("xor2", A=a, B=b)
        if c is None:
            return pair, gate("and2", A=a, B=b)
        return gate("xor2", A=pair, B=c), gate("maj3", A=a, B=b, C=c)

    columns = [[] for _ in range(9)]
    for lane in range(4):
        for i in range(4):
            for j in range(4):
                columns[i + j].append(gate("and2", A=f"a{4 * lane + i}", B=f"b{4 * lane + j}"))

    # Each Dadda layer consumes only bits from the preceding layer. Carries
    # count toward the next column's height but wait until the next layer.
    for height in (13, 9, 6, 4, 3, 2):
        reduced = [[] for _ in columns]
        for bit, column in enumerate(columns):
            column.sort(key=depth.get)
            excess = max(0, len(column) + len(reduced[bit]) - height)
            full, half = divmod(excess, 2)
            for _ in range(full):
                total, carry = add(*column[:3])
                del column[:3]
                reduced[bit].append(total)
                reduced[bit + 1].append(carry)
            if half:
                total, carry = add(*column[:2])
                del column[:2]
                reduced[bit].append(total)
                reduced[bit + 1].append(carry)
            reduced[bit].extend(column)
        columns = reduced

    low = []
    carry = None
    for column in columns[:3]:
        total, carry = add(*column, carry)
        low.append(total)
    boundary = low + [carry] + [net for column in columns[3:] for net in column]

    # A two-bit group forwards its incoming carry when both bits propagate.
    # Compute that group in parallel with the preceding pair's carry.
    outputs = low.copy()
    for bit in (3, 5, 7):
        a, b = columns[bit]
        c, d = columns[bit + 1]
        p = gate("xor2", A=a, B=b)
        q = gate("xor2", A=c, B=d)
        middle = gate("maj3", A=a, B=b, C=carry)
        outputs.append(gate("xor2", A=p, B=carry))
        outputs.append(gate("xor2", A=q, B=middle))
        generate = gate("maj3", A=c, B=d, C=gate("and2", A=a, B=b))
        propagate = gate("and2", A=p, B=q)
        inverted = gate("a22oi", A1=generate, A2=generate, B1=propagate, B2=carry)
        carry = gate("inv", A=inverted)
    return dict(cells=cells, outputs=outputs + [carry]), boundary


def graph():
    """Return gates in topological order and the ten sum bits, LSB first."""
    return _reduction()[0]


def cut():
    """Return the 16 live nets between the low and high carry reductions."""
    return _reduction()[1]
