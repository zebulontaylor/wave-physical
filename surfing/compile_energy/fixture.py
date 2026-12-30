"""Measure two-output transmitters with a mix of one- and two-pin data loads."""

import json
from pathlib import Path
import sys


def fixture():
    # Every TX2 drives two independent XOR loads. The even rails each
    # carry one additional AND input.
    nodes = []
    for i in range(8):
        nodes.append(dict(id=16+i, level=1, op="sxor", args=[2*i, (2*i+3)%16],
                          invert=[False, False]))
    for i in range(4):
        nodes.append(dict(id=24+i, level=1, op="sand", args=[4*i, 4*i+2],
                          invert=[False, False]))
    g = dict(name="tx_bank", inputs=list(range(16)), input_bits=[i//2 for i in range(16)],
             launch=[f"d{i}" for i in range(8)], capture=[f"q{i}" for i in range(12)],
             nodes=nodes, depth=1, outputs=list(range(16, 28)), output_invert=[False]*12)
    rows = []
    for word in (0, 255, 0xa5, 0x5a, 0x5a, 0x3c):
        xor = word ^ ((word >> 1) | ((word & 1) << 7))
        products = sum(int((word >> (2*i)) & 3 == 3) << i for i in range(4))
        rows.append(f"{word:02x} {xor | (products << 8):03x}\n")
    return g, "".join(rows)


if __name__ == "__main__":
    dest = Path(sys.argv[1])
    dest.mkdir(parents=True)
    graph, words = fixture()
    (dest/"tx_bank.json").write_text(json.dumps(graph, separators=(",", ":"))+"\n")
    (dest/"tx_bank.hex").write_text(words)
