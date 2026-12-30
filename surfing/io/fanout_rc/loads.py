"""Check the routed transmitter wires and identify representative first ANDs."""

from hashlib import sha256
import json
from math import ceil
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from surfing.io.boundary import SURF, BUILD
from surfing.wires.report import digest, distribution, extract

HERE = Path(__file__).resolve().parent
ROUTE = BUILD.parent / "wires/fanout"
OUT = BUILD / "fanout_rc"
INDICES = ("t", "n")


def load():
    summary = json.loads((SURF / "wires/fanout.json").read_text())
    names = ("graph.json", "routed.spef", "rc.json", "sink_r.json")
    for name in names:
        if digest(ROUTE / name) != summary["sha256"][name]:
            raise ValueError(f"route mismatch for {name}")
    graph = json.loads((ROUTE / "graph.json").read_text())
    rc, paths = extract((ROUTE / "routed.spef").read_text(), graph["nets"])
    if rc != json.loads((ROUTE / "rc.json").read_text()) or paths != json.loads(
        (ROUTE / "sink_r.json").read_text()
    ):
        raise ValueError("SPEF and saved loads disagree")
    return graph, rc, paths


def collect(graph, rc, paths):
    rails = []
    for bit in range(64):
        name = f"xtx{bit}"
        cell, pins = graph["cells"][name]
        if cell != "surf_tx4" or pins["d"] != f"d{bit}":
            raise ValueError(f"unexpected transmitter {name}")
        for pair in range(4):
            i = 4 * bit + pair
            groups = []
            for rail, suffix in zip(INDICES, "tf", strict=True):
                net = f"{rail}{i}"
                port = f"{suffix}{pair}"
                endpoints = graph["nets"][net]
                if pins[port] != net or endpoints.get(f"{name}:{port}") != "output":
                    raise ValueError(f"bad driver of {net}")
                sinks = sorted(pin for pin, role in endpoints.items() if role == "input")
                if len(sinks) != 2:
                    raise ValueError(f"expected two loads on {net}")
                group = []
                for pin in sinks:
                    instance, terminal = pin.split(":")
                    op, args = graph["cells"][instance]
                    if (
                        op != "sand"
                        or terminal not in ("a" + suffix, "b" + suffix)
                        or args[terminal] != net
                    ):
                        raise ValueError(f"unexpected load on {net}")
                    group.append(pin[:-1])
                groups.append(group)
                if max(paths[pin] for pin in sinks) != rc[net]["max_res_ohm"]:
                    raise ValueError(f"path mismatch on {net}")
                rails.append(
                    (
                        net,
                        rc[net]["cap_ff"],
                        rc[net]["ground_ff"],
                        rc[net]["coupling_ff"],
                        *[value for pin in sinks for value in (pin, paths[pin])],
                    )
                )
            if groups[0] != groups[1]:
                raise ValueError(f"mismatched sink pairs for {i}")
    return rails


def metrics(rails):
    caps = [r[1] for r in rails]
    pairs = sorted((max(caps[2 * i : 2 * i + 2]), i) for i in range(256))
    samples = {}
    for key, rank in (("min", 1), ("median", 128), ("p95", ceil(0.95 * 256)), ("max", 256)):
        cap, i = pairs[rank - 1]
        samples[key] = dict(
            rank=rank,
            id=i,
            driver=i // 4,
            max_ff=cap,
            sinks=[pin.split(":")[0] for pin in rails[2 * i][4::2]],
        )
    reference = json.loads((HERE.parent / "wire.json").read_text())["cases"][0]
    return dict(
        cap_ff=distribution(caps),
        pair_max_ff=distribution(x for x, _ in pairs),
        path_ohm=distribution(v for row in rails for v in row[5::2]),
        examples=samples,
        reference_ff=reference["wire_ff"],
        above_reference=sum(c > reference["wire_ff"] for c in caps),
    )


def hashes():
    return {
        s: sha256((SURF / s).read_bytes()).hexdigest()
        for s in ("io/fanout_rc/loads.py", "io/wire.json", "wires/fanout.json")
    }


def main():
    rows = collect(*load())
    result = dict(
        source_sha256=hashes(),
        **metrics(rows),
        columns=[
            "rail",
            "cap_ff",
            "ground_ff",
            "coupling_ff",
            "sink_a",
            "ohm_a",
            "sink_b",
            "ohm_b",
        ],
        rails=rows,
    )
    path = OUT / "loads.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(metrics(rows))


if __name__ == "__main__":
    main()
