"""Rank measured detours and export wire loads for another placement."""

from argparse import ArgumentParser
import json
from pathlib import Path

from surfing.compile_rc import estimate_net
from surfing.wires.report import digest, group

from . import partition, place


def classify(rows, *, limit):
    """Use the same eligibility and priority as the measured placement objective."""
    if limit < 1:
        raise ValueError("positive limit required")
    if not rows:
        return dict(nets=0, eligible=0, targets=[])
    peak = max(row["estimated_ff"] for row in rows)
    ranked = []
    for row in rows:
        measured, estimated = row["measured_ff"], row["estimated_ff"]
        weight = partition.detour_weight(measured, estimated, peak)
        if weight:
            ranked.append(dict(row, weight=weight, ratio=measured / max(1.0, estimated)))
    ranked.sort(key=lambda row: (-row["weight"], -row["measured_ff"], row["net"]))
    targets = [
        {key: round(v, 6) if isinstance(v, float) else v for key, v in row.items()}
        for row in ranked[:limit]
    ]
    return dict(nets=len(rows), eligible=len(ranked), targets=targets,
                estimated_peak_ff=round(peak, 6),
                measured_peak_ff=max(row["measured_ff"] for row in rows),
                largest_weight=round(ranked[0]["weight"], 6) if ranked else 0.0)


def layout_at(path):
    """Read only placement inputs, before or after the global router runs."""
    topology = json.loads((path/"graph.json").read_text())["topology"]
    if topology == "compiled_registered":
        from surfing.compile_io.pressure import planned
        layout = planned(path)
        placement_hash = layout.graph["source_placement_sha256"]
    elif topology == "compiled":
        layout = place.read(path)
        placement_hash = digest(path/"placement.tcl")
    else:
        raise ValueError("expected a compiled core or a registered compiler route")
    return layout, placement_hash


def report(path, *, limit=4):
    """Read one verified SPEF and return both the ranked summary and complete feedback."""
    path = Path(path)
    if not (path/"audit.json").is_file():
        raise ValueError("detour analysis needs a completed, audited route")
    layout, placement_hash = layout_at(path)
    snapshot = partition.bind_control(layout.graph, placement_hash, path)
    snapshot["pins_sha256"] = partition.pin_digest(layout.graph)
    rows = {"data": [], "branch": [], "leaf": []}
    for name, measured in snapshot["measured"].items():
        estimate = estimate_net(layout, name)
        rows[group(name)].append(dict(net=name, measured_ff=measured["cap_ff"],
                                      max_res_ohm=measured["max_res_ohm"], estimated_ff=estimate["cap_ff"]))
    families = {key: classify(values, limit=limit) for key, values in rows.items()}
    return dict(topology=layout.graph["topology"], families=families, threshold_ratio=partition.DETOUR_RATIO,
                eligible=sum(f["eligible"] for f in families.values()),
                identity=snapshot["identity"], spef_sha256=snapshot["spef_sha256"],
                pins_sha256=snapshot["pins_sha256"], loads_sha256=snapshot["loads_sha256"]), snapshot


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--limit", type=int, default=4, help="reported targets per class")
    parser.add_argument("--write-control", type=Path, help="new file for the full --wire-control snapshot")
    args = parser.parse_args()
    try:
        result, snapshot = report(args.folder, limit=args.limit)
        if args.write_control:
            with args.write_control.open("x") as output:
                output.write(json.dumps(snapshot, indent=2, sort_keys=True, allow_nan=False)+"\n")
        print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
