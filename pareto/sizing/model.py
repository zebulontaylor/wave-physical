"""Export the TT arithmetic graph after applying a common drive-strength set."""

import argparse
from dataclasses import replace
from pathlib import Path

from search import TOP, TRIALS, TT, combined, digest, read, replicated, scenarios, seed, strip
from balance.pareto.snapshot import encode, save


def export(tag, plan, out):
    raw, original, trial, baseline = seed(tag)
    if original["mapped_sha256"] != plan["mapped_sha256"]:
        raise ValueError("incompatible tile")
    launches = [e for e in original["edits"] if "resize" in e]
    sizes = [e for e in plan["edits"] if "resize" in e]
    if sizes[:len(launches)] != launches:
        raise ValueError("launch drivers changed")
    candidates = {e["instance"]: e for e in sizes[len(launches):]}
    if len(candidates) + len(launches) != len(sizes):
        raise ValueError("duplicate arithmetic gates")
    result = combined(tag, trial, baseline, candidates, replicated(candidates))
    _, launch, inputs = scenarios(raw, result)
    starts = {v: tuple(times[:, 1]) for v, times in launch.items()}
    adjusted = {}
    for v, paths in inputs.items():
        adjusted[v] = [replace(arc, early=d[0, 1], late=d[1, 1])
                       for arc, (_, _, d) in zip(raw.inputs[v], paths, strict=True)]
    model = strip(replace(raw, launch=starts, inputs=adjusted), original)
    payload = dict(top=TOP, mapped_sha256=plan["mapped_sha256"], resizes=sizes,
                   seed_sha256=digest(TRIALS / tag / "route" / TOP / "trial.json"),
                   corners={TT: encode(model, trial["windows"][TT]["pulse_floor_ps"])})
    save(out, payload)
    print(tag, len(candidates), "resized cells", len(model.guard), "logic outputs", out)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("plan", type=Path)
    cli.add_argument("outdir", type=Path)
    cli.add_argument("tags", nargs="+")
    args = cli.parse_args()
    args.outdir.mkdir(exist_ok=True, parents=True)
    for name in args.tags:
        export(name, read(args.plan), args.outdir / f"drive-{name}.json.gz")
