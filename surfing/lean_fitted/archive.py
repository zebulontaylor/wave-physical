"""Validate the absolute event frames and combine the nominal and extended sweeps."""

from collections import Counter
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.lean_fitted.measure import ARITY, BUILD, HERE, VDD, build, family, patterns


def require(ok, message):
    if not ok:
        raise ValueError(message)


def combine(a, b):
    for key in a.keys()-{"observations","batches"}:
        require(a[key] == b[key], f"different {key} between training sweeps")
    return a | {k:a[k]+b[k] for k in ("observations","batches")}


def check(table, holdout=False):
    lib = family.cells(**family.PROFILES["inset_gds"])["dual.spice"]
    require(table["corner"] == "tt" and table["period_ps"] == 480 and
            table["holdout"] == holdout and table["voltage_v"] == VDD and
            table["includes_sha256"]["dual.spice"] == sha256(lib.encode()).hexdigest(),
            "wrong extracted library or operating point")
    batches = iter(table["batches"])
    stream = iter(table["observations"])
    result = {}
    for extended in ([False] if holdout else [False, True]):
        for op in ARITY:
            specs = list(patterns(op, holdout, extended))
            for load in sorted({s["load_ff"] for s in specs}):
                chosen = [s for s in specs if s["load_ff"] == load]
                base = sum(s["load_ff"] == load for s in patterns(op)) if extended else 0
                batch = next(batches)
                text, inputs, stop = build(op, chosen, holdout=holdout)
                require(batch["trials"] == chosen and batch["op"] == op and
                        batch["load_ff"] == load and batch["deck_sha256"] == sha256(text.encode()).hexdigest(),
                        "stale deck or stimulus")
                summary = result.setdefault(op, Counter())
                pairs = Counter()
                for spec in inputs:
                    spec["trial_id"] += base
                    row = next(stream)
                    require(all(row[k] == v for k,v in spec.items()), "changed input geometry")
                    if row["prev"] is not None:
                        pairs[row["prev"],row["word"]] += 1
                    out = row["out_ps"]
                    require(out is None or 0 < out[0] < out[1] < stop, "invalid pulse frame")
                    first = min(x[0] for x in [*spec["args_ps"],spec["fast_ps"]])
                    ready = row["ready_ps"]
                    require(ready is None or ready < first, "late precharge")
                    if row["valid"]:
                        require(out is not None and out[0] > row["trigger_ps"] and
                                row["peak_v"] >= .9*VDD and row["quiet_v"] < .5*VDD and
                                ready is not None and row["gap_v"] <= .1*VDD and
                                row["precharge_v"] >= .9*VDD, "invalid acceptance")
                    summary.update(events=1, ordered_pairs=int(row["prev"] is not None),
                                   below_90=int(row["peak_v"] < .9*VDD),
                                   missing=int(out is None), reset=int(ready is None),
                                   accepted=int(row["valid"]))
                alphabet = range(1 << ARITY[op])
                require(pairs == Counter(dict.fromkeys(product(alphabet, repeat=2), len(chosen))),
                        "incomplete directed transitions")
    require(next(batches, None) is None and next(stream, None) is None, "unmatched observations")
    return result


def archive(folder):
    def read(name):
        return json.loads((folder / name).read_bytes())
    if folder == BUILD:
        table = combine(read("tt.json"), read("late.json"))
        (folder / "training.json").write_text(json.dumps(table,separators=(",",":"),allow_nan=False)+"\n")
    else:
        table = read("tt.json")
    for dataset, held in ((table, False), (read("holdout.json"), True)):
        print("Holdout" if held else "Training")
        for key, counts in check(dataset, held).items():
            print(key, dict(counts))


if __name__ == "__main__":
    archive(BUILD if sys.argv[1:] == ["--combine"] else HERE)
