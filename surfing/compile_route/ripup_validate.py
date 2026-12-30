"""Measure wire prediction error against the guides that actually went through extraction."""

from argparse import ArgumentParser
import json
from math import ceil, fsum
from pathlib import Path

from surfing.compile_route.ripup import grid, PathTree
from surfing.wires.report import digest, extract, group

FAMILIES = ("data","spine","branch","leaf","tap","stretch")


def errors(rows):
    values = sorted(abs(a-b) for a,b in rows)
    return dict(n=len(values),mae_ff=round(fsum(values)/len(values),6),
                p95_ff=round(values[ceil(.95*len(values))-1],6),maximum_ff=round(values[-1],6),
                false_positive=sum(a>50>=b for a,b in rows),
                missed=sum(a<=50<b for a,b in rows))


def measure(path):
    model = Path(__file__).with_name("ripup_fit.json")
    params = json.loads(model.read_text())
    base,slope,via,sinks = params["weights"]
    sources = {n:digest(path/n) for n in ("capacity.tsv","imported.guide","graph.json","routed.spef","rc.json")}
    if any(src["routed.spef"]==sources["routed.spef"] for src in params["sources"]):
        raise ValueError("use an independent extraction")
    pitch,_ = grid.capacity((path/"capacity.tsv").read_text())
    die = grid.die_size(path)
    guides = grid.parse((path/"imported.guide").read_text())
    graph = json.loads((path/"graph.json").read_text())
    actual,_ = extract((path/"routed.spef").read_text(),graph["nets"])
    if guides.keys()!=actual.keys() or actual!=json.loads((path/"rc.json").read_text()):
        raise ValueError("guide and SPEF inventory differ")
    rows = {}
    for name,r in sorted(actual.items()):
        if group(name) not in FAMILIES:
            continue
        t = PathTree.make(*grid.expand(guides[name],pitch,die),pitch)
        fitted = base+slope*t.cap_ff+via*t.via_count+sinks*(len(graph["nets"][name])-2)
        rows[name] = dict(raw=t.cap_ff, fitted=round(fitted,6),
                          raw_plus_10=round(1.1*t.cap_ff,6), measured=r["cap_ff"])
    references = {}
    summary = {}
    for key in ("raw","raw_plus_10","fitted"):
        references[key] = max(rows,key=lambda n:rows[n][key])
        summary[key] = errors([(r[key],r["measured"]) for r in rows.values()])
    references["measured"] = max(rows,key=lambda n:rows[n]["measured"])
    return dict(sha256=sources, model_sha256=digest(model), summary=summary,
                measured_over_50=sum(r["measured"]>50 for r in rows.values()),
                peak=references, witnesses={n:rows[n] for n in sorted(set(references.values()))})


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("paths",type=Path,nargs="+")
    args = parser.parse_args()
    print(json.dumps({p.name:measure(p) for p in args.paths},indent=2,allow_nan=False))
