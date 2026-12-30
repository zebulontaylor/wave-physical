"""Reuse the loaded 104-sink tile_cm3100 clock topology in a SPICE test."""

from collections import Counter
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent


def extract():
    sys.path.insert(0, str(HERE.parents[1]))
    from surfing.reference import hd, reference
    with TemporaryDirectory() as directory:
        ports = hd.stage(Path(directory), "tt")
    cells, caps, hashes = reference.read_route("tile_cm3100", ports)
    launch, capture = {}, {}
    lines = []
    nets = set()
    for name, (kind, pins) in cells.items():
        if kind.startswith("dfxtp"):
            d, q = reference.signal(pins["D"]), reference.signal(pins["Q"])
            if d.startswith("d") and d[1:].isdigit():
                launch[int(d[1:])] = pins["CLK"]
            elif q.startswith("q") and q[1:].isdigit():
                capture[int(q[1:])] = pins["CLK"]
            else:
                raise ValueError(f"unexpected register {name}")
        elif name.startswith("clk"):
            args = " ".join((pins | reference.POWER)[p] for p in ports[kind])
            lines.append(f"X{name} {args} {kind}")
            nets.update(p for p in pins.values() if p.startswith("clk"))
    if len(launch) != 64 or len(capture) != 40 or len(nets) != 10 or len(lines) != 15:
        raise ValueError("incomplete clock data")
    for node in sorted(nets):
        if caps[node]:
            lines.append(f"C{node} {node} 0 {caps[node]}p")
    launch = [launch[i] for i in range(64)]
    capture = [capture[i] for i in range(40)]
    drivers = [Counter(launch[i:i+16]).most_common(1)[0][0] for i in range(0, 64, 16)]
    leaves = sorted(set(launch + capture))
    if len(leaves) != 8 or not set(leaves) <= nets:
        raise ValueError("incomplete clock leaves")
    return dict(source_sha256=hashes, cells_and_wires=lines, launch=launch,
                capture=capture, drivers=drivers, leaves=leaves)


if __name__ == "__main__":
    print(json.dumps(extract(), indent=2))
