"""Summarize prediction coverage and optionally compare completed routed controls."""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path

from .compare import compare, digest
from .model import score
from .report import parse, predict_layout, read_layout

HERE = Path(__file__).resolve().parent


def compact(value):
    if isinstance(value, dict):
        return {k:compact(v) for k,v in value.items()}
    if isinstance(value, list):
        return [compact(v) for v in value]
    if isinstance(value, float):
        return round(value, 6)
    return value


def summarize(result):
    rows = result["rc"]
    def peak(label):
        nets = [n for n,r in rows.items() if r["class"] in label]
        if not nets:
            return None
        net = max(nets, key=lambda n:rows[n]["cap_ff"])
        return dict(net=net, cap_ff=rows[net]["cap_ff"])
    return dict(**result["summary"], classes=dict(sorted(Counter(r["class"] for r in rows.values()).items())),
                data=peak({"logic","transmitter"}), leaves=peak({"leaf"}),
                witnesses={k:entries[0] for k,entries in result["limits"].items() if entries})


def audit(folder, routed=False):
    layout = read_layout(folder)
    source = "preflight.json" if (folder/"preflight.json").is_file() else "placed.def"
    graph = layout.graph
    placed = predict_layout(layout)
    if score(layout) != placed["summary"]:
        raise ValueError("quick and full costs differ")
    report = dict(design=graph["design"], depth=graph.get("depth"), cells=len(layout.instances),
                  sha256={k:digest(folder/k) for k in ("graph.json","cells.lef",source)},
                  placement=summarize(placed))
    if routed:
        name = "imported.guide" if (folder/"imported.guide").exists() else "route.guide"
        routed_prediction = predict_layout(layout, parse((folder/name).read_text()))
        report["guide"] = summarize(routed_prediction)
        report["sha256"][name] = digest(folder/name)
        report["placement_error"] = compare(folder, placed)
        report["guide_error"] = compare(folder, routed_prediction)
    return compact(report)


def report(folders, routed):
    names = (HERE/"sharing.json", HERE.parent/"pre_rc/inset.json", HERE.parent/"pre_rc/guide_inset.json")
    return dict(coefficients={p.name:digest(p) for p in names},
                designs=[audit(p, routed) for p in folders])


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="+")
    parser.add_argument("--routed", action="store_true", help="check measurements for each folder")
    args = parser.parse_args()
    print(json.dumps(report(args.folders, args.routed), indent=2, allow_nan=False))
