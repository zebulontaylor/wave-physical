"""Compare dot loads and the four copies of one TX2 parity output."""

import json
from argparse import ArgumentParser
from collections import defaultdict

from surfing.compact_rc.deck import BUILD, design
from surfing.compact_rc.loads import nominal
from surfing.pre_rc.estimate import predict
from surfing.pre_rc.guide import predict as guide_prediction
from surfing.tile.trace import payload_sha256, read_raw

from .reset import troughs
from .run import HERE, TRIAL


def capacitance():
    d, graph = design(TRIAL)
    wires, _, _ = nominal(d["deck"], graph)
    placed = predict(TRIAL)["rc"]
    raw = predict(TRIAL, model=None)["rc"]
    actual = json.loads((TRIAL / "rc.json").read_bytes())
    if placed.keys() != actual.keys() or raw.keys() != actual.keys():
        raise ValueError("loaded nets changed")
    groups = defaultdict(list)
    for net, record in placed.items():
        groups[record["class"]].append(net)
    groups["total"] = list(placed)
    result = {}
    for label, nets in groups.items():
        table = dict(
            tiny=[wires[n] for n in nets],
            raw=[raw[n]["cap_ff"] for n in nets],
            placed=[placed[n]["cap_ff"] for n in nets],
            coupled=[actual[n]["cap_ff"] for n in nets],
        )
        result[label] = {"nets": len(nets), **{m: round(sum(values), 6) for m, values in table.items()}}
    return result


def repeated_cell():
    route = TRIAL.parent / "cut2_tx2"
    graph = json.loads((route / "graph.json").read_bytes())
    placed = predict(route)["rc"]
    guided = guide_prediction(route)["rc"]
    actual = json.loads((route / "rc.json").read_bytes())
    tile = json.loads((HERE.parent / "compact_rc/evidence/tile640_coupled.json").read_bytes())
    raw = BUILD / "tile640_coupled/trace.raw"
    if payload_sha256(raw) != tile["samples_sha256"]:
        raise ValueError("expected archived TX2 full-tile waveform")
    time, signals = read_raw(raw, tile["source"]["stop_ps"])

    def detail(net):
        p, g, a = placed[net], guided[net], actual[net]
        return dict(
            net=net,
            estimated_ff=round(p["cap_ff"], 6),
            guide_ff=round(g["cap_ff"], 6),
            actual_ff=a["cap_ff"],
            estimated_max_ohm=round(p["max_res_ohm"], 6),
            guide_max_ohm=round(g["max_res_ohm"], 6),
            actual_max_ohm=a["max_res_ohm"],
        )

    rows = []
    for index in range(4):
        gate = 256 + 242 * index + 140 - 64
        op, ports = graph["cells"][f"xg{gate}"]
        if op != "sxor3" or ports["yf"] != f"n{gate}":
            raise ValueError("expected local gate 140 in each quadrant")
        resets = troughs(time, signals, [ports["yt"], ports["yf"]])
        rows.append(
            dict(
                gate=gate,
                signals={key: detail(ports[key]) for key in ("yt", "yf", "fast")},
                last_reset=resets[-1],
                worst_reset=max(resets, key=lambda r: r["volts"]),
            )
        )
    signals = [n for n in actual if n.startswith(("n", "t")) and n[1:].isdigit()]

    def largest(rc):
        return sorted(signals, key=lambda n: (-rc[n]["cap_ff"], n))[:10]

    return dict(
        samples_sha256=tile["samples_sha256"],
        copies=rows,
        actual_top10=[detail(n) for n in largest(actual)],
        placed_top10=largest(placed),
        guide_top10=largest(guided),
    )


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("--save", action="store_true")
    args = p.parse_args()
    report = dict(dot_ff=capacitance(), tile=repeated_cell())
    target = HERE / "loads.json"
    if args.save:
        target.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    elif report != json.loads(target.read_bytes()):
        raise ValueError("load comparison changed")
    print(report["dot_ff"]["total"], [row["last_reset"] for row in report["tile"]["copies"]])
