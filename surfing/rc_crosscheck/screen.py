"""Estimate the extraction shift on wire C and test it on a third route."""

from argparse import ArgumentParser
from collections import defaultdict
import json
from math import ceil
from pathlib import Path
from statistics import mean
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.rc_crosscheck.compare import HERE, digest, estimate, guide, incident, load

FIT_ROUTES = ("padfree", "pack134")
STAGES = ("openrcx", "placement", "guide")
TABLE = HERE/"screen.json"


def family(group):
    if group in ("ladder", "branch", "tap"):
        return "timing_tree"
    if group in ("leaf", "logic", "transmitter"):
        return group
    return "boundary"


def sample(top):
    route, graph, wires, cells, magic, _, _, _ = load(top)
    nets = graph["nets"]
    local = incident(cells, nets)
    routed = incident(wires, nets)
    flat = incident(magic, nets)
    placed = estimate.predict(route)["rc"]
    guides = "imported.guide" if top == "folded" else "route.guide"
    guided = guide.predict(route, guide=guides)["rc"]
    for net, row in placed.items():
        yield dict(net=net, family=family(row["class"]), local=local[net].total(),
                   flat=flat[net].total(), openrcx=routed[net].total(), placement=row["cap_ff"],
                   guide=guided[net]["cap_ff"])


def residual(row, scale, stage):
    return row["flat"]-row["local"]-scale*row[stage]


def fit(rows):
    """Fit the wire factor on known routes, then a one-sided error per predictor."""
    groups = defaultdict(list)
    for row in rows:
        groups[row["family"]].append(row)
    table = {}
    for group, items in sorted(groups.items()):
        scale = round(sum(r["flat"]-r["local"] for r in items)/sum(r["openrcx"] for r in items), 6)
        tail = {}
        for stage in STAGES:
            errors = sorted(residual(r, scale, stage) for r in items)
            tail[stage] = max(0., round(errors[ceil(.95*len(errors))-1], 6))
        table[group] = dict(nets=len(items), wire_factor=scale, extra95_ff=tail)
    return table


def projected_ff(value, model, stage, high=False):
    """Scale the estimated wire once. Cell models and explicit Q loads stay fixed."""
    return model["wire_factor"]*value + (model["extra95_ff"][stage] if high else 0.)


def predict(folder, stage="placement", high=False, guide_file="route.guide"):
    """Return the pre_rc schema. No target extraction is required."""
    if stage == "placement":
        base = estimate.predict(folder)
    elif stage == "guide":
        base = guide.predict(folder, guide=guide_file)
    else:
        raise ValueError(f"unknown estimator {stage}")
    table = json.loads(TABLE.read_text())["fit"]
    for row in base["rc"].values():
        row["cap_ff"] = projected_ff(row["cap_ff"], table[family(row["class"])], stage, high)
    return base


def score(rows, table):
    def evaluate(items, stage):
        errors, upper = {}, {}
        for r in items:
            model = table[r["family"]]
            errors[r["net"]] = residual(r, model["wire_factor"], stage)
            upper[r["net"]] = r["flat"]-r["local"]-projected_ff(r[stage], model, stage, True)
        worst = max(upper, key=upper.get)
        return dict(nets=len(items), original_mae_ff=round(mean(abs(residual(r, 1., stage))
                                                              for r in items), 5),
                    scaled_mae_ff=round(mean(map(abs, errors.values())), 5),
                    mean_uncovered_ff=round(mean(errors.values()), 5),
                    above_high=sum(e > 0 for e in upper.values()),
                    worst_above_ff=round(max(0., upper[worst]), 5),
                    worst_net=worst if upper[worst] > 0 else None)

    groups = {"all":rows, **{g:[r for r in rows if r["family"] == g] for g in table}}
    return {g:{s:evaluate(items, s) for s in STAGES} for g, items in groups.items()}


def report():
    table = fit(r for top in FIT_ROUTES for r in sample(top))
    result = score(list(sample("folded")), table)
    return dict(training=list(FIT_ROUTES), test="folded",
                references={p.name:digest(p) for p in (
                    HERE/"results.json", HERE/"pack134.json", HERE/"folded.json",
                    estimate.DEFAULT, guide.DEFAULT)},
                fit=table, test_error=result)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("folder", nargs="?", type=Path, help="estimate from a target placement")
    parser.add_argument("--stage", choices=("placement", "guide"), default="placement")
    parser.add_argument("--guide-file", default="route.guide")
    parser.add_argument("--high", action="store_true", help="apply each family's 95th percentile error")
    args = parser.parse_args()
    result = report() if args.folder is None else predict(
        args.folder, args.stage, args.high, args.guide_file)
    print(json.dumps(result, indent=2, allow_nan=False))
