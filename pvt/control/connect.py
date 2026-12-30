"""Join two OpenRCX SPEFs at the reference port, probe and tap wires."""

from collections import defaultdict
from decimal import Decimal

LINK_R_OHM = 15
LINK_C_PF = Decimal("0.001")


def connect(control, sensor, width=4):
    """Preserve both RC trees and coupling references across renamed nodes."""
    links = {"probe", *(f"taps[{i}]" for i in range(width))}
    shared = links | {"ref_clk"}
    ports, nets, ids = {}, defaultdict(list), {}
    header = None

    def index(name):
        return ids.setdefault(name, f"*{len(ids) + 1}")

    for side, text in enumerate((control, sensor)):
        top = ("control", "sensor")[side]
        preamble, body = text.split("*NAME_MAP\n")
        units = preamble[preamble.index("*DESIGN_FLOW"):]
        if header is None:
            metadata = preamble[preamble.index("*DATE"):preamble.index("*DESIGN_FLOW")]
            header = units
        if units != header or "*C_UNIT 1 PF" not in units or "*R_UNIT 1 OHM" not in units:
            raise ValueError("inconsistent SPEF units")
        mapping, body = body.split("*PORTS\n")
        names = dict(line.split() for line in mapping.splitlines() if line.strip())
        io, *blocks = body.split("*D_NET ")
        local = dict(line.split() for line in io.splitlines() if line.strip())
        if side and set(local) != links | {"clk"}:
            raise ValueError("unexpected sensor interface")
        if local.get("clk" if side else "ref_clk") != "I":
            raise ValueError(f"missing {top} reference clock input")
        for link in links:
            drives = (link == "probe") != bool(side)
            if local.get(link) != ("O" if drives else "I"):
                raise ValueError(f"missing or reversed {top} port {link}")
        for name, direction in local.items():
            if name not in links:
                ports["ref_clk" if name == "clk" else name] = direction

        def translate(token):
            node, sep, suffix = token.partition(":")
            if node.startswith("*") and node[1:].isdigit():
                name = names[node]
                if name == "clk" and side:
                    name = "ref_clk"
                elif name not in local:
                    name = f"{top}/{name}"
                # Both routes can use the same node numbers on a shared net.
                if name in shared and suffix.isdigit():
                    if int(suffix) >= 1000000:
                        raise ValueError("reserved SPEF node number")
                    suffix = str(int(suffix) + side * 1000000)
                return index(name) + sep + suffix
            if token in links:
                return f"{index(token)}:{2000000 + side}"
            return "ref_clk" if token == "clk" and side else token

        for block in blocks:
            line, body = block.strip().removesuffix("*END").split("\n*CONN\n")
            raw, cap = line.split()
            conn, body = body.split("*CAP\n")
            caps, resistors = body.split("*RES\n")
            conns = []
            for entry in conn.splitlines():
                fields = entry.split()
                if fields[0] == "*P" and (fields[1] in links or (side and fields[1] == "clk")):
                    continue
                conns.append(" ".join(map(translate, fields)))

            def values(rows):
                return [" ".join(map(translate, row.split()[1:])) for row in rows.splitlines()]

            nets[translate(raw)].append((Decimal(cap), conns, values(caps), values(resistors)))

    out = ['*SPEF "ieee 1481-1999"', '*DESIGN "pvt_pair"', metadata + header, "*NAME_MAP"]
    out.extend(f"{i} {name}" for name, i in ids.items())
    out.append("*PORTS")
    out.extend(f"{name} {direction}" for name, direction in ports.items())
    paired = {ids[n] for n in shared}
    if paired - nets.keys() or any(len(rows) != 1 + (net in paired) for net, rows in nets.items()):
        raise ValueError("missing or extra connections between blocks")
    for net, blocks in nets.items():
        total = sum(b[0] for b in blocks)
        conn, caps, resistors = ([row for block in blocks for row in block[i]] for i in (1, 2, 3))
        if len(blocks) == 2 and net != ids["ref_clk"]:
            total += LINK_C_PF
            caps += [f"{net}:{i} {LINK_C_PF / 2}" for i in (2000000, 2000001)]
            resistors.append(f"{net}:2000000 {net}:2000001 {LINK_R_OHM}")
        out.extend([f"*D_NET {net} {total}", "*CONN", *conn])
        for kind, rows in (("*CAP", caps), ("*RES", resistors)):
            out.append(kind)
            out.extend(f"{i} {row}" for i, row in enumerate(rows, 1))
        out.append("*END")
    return "\n".join(out) + "\n"
