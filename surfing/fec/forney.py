"""Check the registered products against consecutive lane-zero Forney operations."""

from argparse import ArgumentParser
import json
from pathlib import Path

from surfing.compile import emit
from .streams import HERE, read, require

POWERS = {"fec_pow3_wave": 3, "fec_pow15_wave": 15}
INDICES = {"train": list(range(8, 15)), "holdout": list(range(8))}
EVIDENCE = HERE / "products.json"


def multiply(a, b):
    """Polynomial product reduced by x^10 + x^3 + 1."""
    out = 0
    for i in range(10):
        if b >> i & 1:
            out ^= a << i
    while out.bit_length() > 10:
        out ^= 0x409 << (out.bit_length() - 11)
    return out


def power(x, exponent):
    out = 1
    for _ in range(exponent):
        out = multiply(out, x)
    return out


def capture(path):
    trace = read(path)
    roots = []
    for j, r in enumerate(trace["words"][0]["roots"]):
        require(r["position"] == 8*j and r["edge"] == j+134 and r["HIT"],
                "nonconsecutive root or lane")
        require(r["D3"] == r["P3"] and r["D15"] == r["P15"] and r["FIX"] == r["MAG"],
                "Forney kernel and decoding lane disagree")
        roots.append([r[k] for k in ("D", "N", "P3", "P15", "MAG")])
    return dict(indices=INDICES, roots=roots, columns=["D", "N", "P3", "P15", "MAG"],
                log_sha256=trace["log_sha256"])


def check(top, evidence, *, exhaustive=False):
    exponent = POWERS[top]
    g = read(HERE / top / "graph.json")
    emit.levels(g)
    require(g["name"] == top and len(g["launch"]) == len(g["outputs"]) == 10,
            "different graph")
    if exhaustive:
        for x in range(1024):
            require(emit.evaluate(g, x)[1] == power(x, exponent), "wrong field power")
    require(evidence["indices"] == INDICES and len(evidence["roots"]) == 15, "wrong launch indices")
    rows, seen = {}, set()
    for burst, indices in INDICES.items():
        rows[burst] = emit.vectors(HERE / top / (burst + ".hex"))
        for j, (x, y) in zip(indices, rows[burst], strict=True):
            d, numerator, p3, p15, correction = evidence["roots"][j]
            require(x not in seen and d and x == d and correction
                    and multiply(correction, d) == numerator, "wrong denominator or magnitude")
            require(y == (p3 if exponent == 3 else p15) == power(d, exponent)
                    == emit.evaluate(g, x)[1], "wrong registered product")
            seen.add(x)
    for i in range(10):
        require({y >> i & 1 for _, y in rows["train"]} == {0, 1}, "static training output")
    return g, rows


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--trace", type=Path, help="wave-fec-products trace.json")
    p.add_argument("--record", action="store_true")
    args = p.parse_args()
    if args.record and not args.trace:
        p.error("--record requires --trace")
    evidence = capture(args.trace) if args.trace else read(EVIDENCE)
    for name in POWERS:
        check(name, evidence, exhaustive=True)
        print("Matched", name, "on all 1,024 inputs and 15 consecutive roots")
    if args.record:
        EVIDENCE.write_text(json.dumps(evidence, sort_keys=True, indent=2) + "\n")
    elif args.trace:
        require(evidence == read(EVIDENCE), "different CAE log or launch stream")


if __name__ == "__main__":
    main()
