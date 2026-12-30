"""Bind the physical bursts to their exact source indices and CAE launch results."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path

from surfing.compile import emit

HERE = Path(__file__).resolve().parent
TOPS = {"fec4_wave": 4, "fec8_wave": 8}
INDICES = {"train": [2, 3, 4, 5, 10, 11, 12, 13], "holdout": list(range(170, 178))}


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def require(test, reason):
    if not test:
        raise ValueError(reason)


def partial(word, count):
    """Horner evaluation, first symbol in the low bits. Multiply by alpha^17 via shifts."""
    if not 0 <= word < (1 << (10 * count)):
        raise ValueError("input exceeds the kernel width")
    value = 0
    for _ in range(count):
        for _ in range(17):
            value = (value << 1) ^ (0x409 if value & 0x200 else 0)
        value ^= word & 1023
        word >>= 10
    return value


def capture(run):
    plan = read(run / "plan.json")
    inputs = (run / "fec.hex").read_text().splitlines()
    clocks = int(inputs.pop(0))
    require(clocks == len(inputs) == plan["cycles"] and digest(run / "fec.hex") == plan["stream_sha256"],
            "different clock stream")
    outputs = [row.split() for row in (run / "fec.log").read_text().splitlines()
               if row.startswith("K ")]
    require(len(outputs) == clocks, "missing CAE launches")
    for i, (src, row) in enumerate(zip(inputs, outputs, strict=True)):
        word = int(src.split()[2], 16)
        require(int(row[1]) == i and len(row) == 5, "CAE launch order changed")
        for j, count in enumerate(TOPS.values(), 2):
            data = word & ((1 << (10 * count)) - 1)
            require(partial(data, count) == int(row[j], 16), f"kernel mismatch at index {i}")
        require((int(row[4], 16) >> 170) & 1023 == int(row[3], 16), "different lane 17")
    selected = {str(i): [inputs[i].split()[2], *outputs[i][2:4]]
                for burst in INDICES.values() for i in burst}
    return dict(layout=["data", "fec4", "fec8"], launches=clocks, selected=selected,
                indices=INDICES, sha256={name: digest(run / name)
                    for name in ("fec4.sv", "fec8.sv", "fec.hex", "fec.log")})


def check(top, evidence):
    count = TOPS[top]
    base = HERE / top
    g = read(base / "graph.json")
    emit.levels(g)
    require(g["name"] == top and len(g["launch"]) == 10 * count and len(g["outputs"]) == 10,
            "different kernel")
    require(evidence["indices"] == INDICES, "wrong launch indices")
    # Both implementations must implement the same linear map on every basis vector.
    require(all(n["op"] in {"sbuf", "sxor", "sxor3"} for n in g["nodes"]),
            "nonlinear gate in syndrome graph")
    for word in [0, *(1 << i for i in range(10 * count))]:
        require(emit.evaluate(g, word)[1] == partial(word, count), "different parity matrix")
    seen = set()
    rows = {}
    for name, indices in INDICES.items():
        rows[name] = emit.vectors(base / (name + ".hex"))
        for i, (word, result) in zip(indices, rows[name], strict=True):
            raw, four, eight = evidence["selected"][str(i)]
            source = int(raw, 16) & ((1 << (10 * count)) - 1)
            require(word == source and result == int(four if count == 4 else eight, 16)
                    == partial(word, count) == emit.evaluate(g, word)[1],
                    f"different answer on {top} launch {i}")
            require(word not in seen, "reused input")
            seen.add(word)
    for i in range(10):
        require({(y >> i) & 1 for _, y in rows["train"]} == {0, 1}, "static training output")
    return g, rows


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--cae", type=Path, help="retrieved wave-fec run directory")
    p.add_argument("--record", action="store_true")
    a = p.parse_args()
    path = HERE / "stream.json"
    if a.record and not a.cae:
        p.error("--record requires --cae")
    evidence = capture(a.cae) if a.cae else read(path)
    for top in TOPS:
        check(top, evidence)
        print("Matched", top, "basis and", sum(map(len, INDICES.values())), "burst words")
    if a.record:
        path.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n")
    elif a.cae:
        require(read(path) == evidence, "different CAE source or result")


if __name__ == "__main__":
    main()
