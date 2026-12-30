"""Compare matching physical events, keeping the moving assist as a local reference."""

import json
import sys
from argparse import ArgumentParser
from itertools import chain, pairwise
from pathlib import Path
from statistics import median

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.lean import connected
from surfing.routed_tracking import fixture, measure
from surfing.tile.measure import expected

MOVED = fixture.MOVED
STILL = tuple(j for j in range(6) if j not in MOVED)


def magnitude(fs):
    values = [abs(x) / 1000 for x in fs]
    if not values:
        raise ValueError("No comparable events")
    return {
        "events": len(values),
        "median": round(median(values), 4),
        "low": round(min(values), 3),
        "high": round(max(values), 3),
    }


def graph():
    return connected.circuit("dot4_cut2", 640)["graph"]


def enable(op, value, inputs):
    """50% time the conducting evaluation branch first has all its operands."""
    if op == "smaj":
        return sorted(abs(x) for x in inputs if (x > 0) == value)[1]
    if op == "sand" and not value:
        return min(-x for x in inputs if x < 0)
    return max(map(abs, inputs))


def validate(g, r):
    rows = r["rise_fs"]
    truth = [expected(g, w) for w in r["source"]["words"]]

    def assert_sequence(events, i):
        if any(abs(b) <= abs(a) for a, b in pairwise(events)):
            raise ValueError(f"Nonmonotone crossings at {i}")
        if any(x == 0 or (x > 0) != word[i] for x, word in zip(events, truth, strict=True)):
            raise ValueError(f"Wrong rail at {i}")

    if len(rows["drivers"]) != len(g["inputs"]) + len(g["nodes"]):
        raise ValueError("Missing driver")
    for i, values in enumerate(rows["drivers"]):
        assert_sequence(values, i)
    wires = chain.from_iterable(n["args"] for n in g["nodes"])
    for values, i in zip(rows["inputs"], wires, strict=True):
        assert_sequence(values, i)
    for values, i in zip(rows["receivers"], g["outputs"], strict=True):
        assert_sequence(values, i)
    leaf_ids = {*range(0, 64, 2), *(node["id"] for node in g["nodes"])}
    if set(rows["leaves"]) != {f"f{i}" for i in leaf_ids}:
        raise ValueError("Missing assist")
    for pin, t in rows["leaves"].items():
        if len(t) != len(truth) or t != sorted(set(t)):
            raise ValueError(f"Missing clock at {pin}")
    return truth


def differences(a, b):
    return [abs(y) - abs(x) for x, y in zip(a, b, strict=True)]


def deltas(a, b):
    if a["source"] != b["source"] or a["clamped"] != b["clamped"]:
        raise ValueError("Hold inputs and hardware constant within each phase comparison")
    g = graph()
    truth = validate(g, a)
    validate(g, b)
    left, right = a["rise_fs"], b["rise_fs"]
    pins = a["crossings"]
    data = [differences(x, y) for x, y in zip(left["drivers"], right["drivers"], strict=True)]
    rx = [differences(x, y) for x, y in zip(left["receivers"], right["receivers"], strict=True)]
    timing = {k: differences(left["leaves"][k], right["leaves"][k]) for k in left["leaves"]}

    def rise(pin, other=None):
        return [
            round(1000 * (y - x))
            for x, y in zip(
                pins[pin]["rise_ps"], b["crossings"][other or pin]["rise_ps"], strict=True
            )
        ]

    storage = [[] for _ in truth]
    for bit, i in enumerate(g["outputs"]):
        pin = f"q{bit}"
        for edge in ("rise_ps", "fall_ps"):
            previous, indices = 0, []
            for j, word in enumerate(truth):
                if word[i] != previous and word[i] == int(edge == "rise_ps"):
                    indices.append(j)
                previous = word[i]
            for j, x, y in zip(indices, pins[pin][edge], b["crossings"][pin][edge], strict=True):
                storage[j].append((bit, round(1000 * (y - x))))
    selected = {n["id"] for n in fixture.cone(g)}
    cases = []
    offset = 0
    for n in g["nodes"]:
        i, op = n["id"], n["op"]
        lens = len(n["args"])
        inputs = [zip(*r["inputs"][offset : offset + lens], strict=True) for r in (left, right)]
        offset += lens
        for j, (x, y) in enumerate(zip(*inputs, strict=True)):
            start = enable(op, truth[j][i], x)
            stop = enable(op, truth[j][i], y)
            leaf = f"f{i}"
            fast = timing[leaf][j]
            out = data[i][j]
            cases.append(
                {
                    "i": i,
                    "op": op,
                    "level": n["level"],
                    "cone": i in selected,
                    "j": j,
                    "assist": fast,
                    "drive": out,
                    "enable": stop - start,
                    "delta_in": stop - start - fast,
                    "delta_out": out - fast,
                    "early_phase": start - left["leaves"][leaf][j],
                    "early_drive_phase": abs(left["drivers"][i][j]) - left["leaves"][leaf][j],
                }
            )

    def summary(slots):
        def take(rows):
            return magnitude(x[j] for x in rows for j in slots)

        def summarize(records):
            return {
                key: magnitude(r[key] for r in records)
                for key in ("enable", "assist", "drive", "delta_in", "delta_out")
            }

        records = [r for r in cases if r["j"] in slots]

        def root(crossings):
            return "injection" if "injection" in crossings else "pin_xb0_0_a"

        return {
            "launch_tap": take([rise(root(pins), root(b["crossings"]))]),
            "spine_input": take([rise("pin_xb0_neg0_in")]),
            "taps": take([rise(f"b0_{i}") for i in range(1, 12)]),
            "tx": take(data[:64]),
            "tx_leaves": take([timing[f"f{i}"] for i in range(0, 64, 2)]),
            "rx": take(rx),
            "q": magnitude(x for j in slots for bit, x in storage[j]),
            "q0": magnitude(x for j in slots for bit, x in storage[j] if bit == 0),
            "levels": [summarize([r for r in records if r["level"] == i]) for i in range(1, 12)],
            "bit0": [
                summarize([r for r in records if r["level"] == i and r["cone"]])
                for i in range(1, 10)
            ],
            "rx0": take([rx[0]]),
        }

    return {
        "moved": summary(MOVED),
        "still": summary(STILL),
        "bit0_fs": [r for r in cases if r["j"] in MOVED and r["cone"]],
    }


def loading(cases):
    """Bound the local phase change from moving the boost gates off the tap."""
    cone = [n["id"] for n in fixture.cone(graph())]
    changed = {label: [] for label in ("tx", "assist", "rx0")}
    for when in ("early", "late"):
        on = cases[when]["rise_fs"]
        off = cases["no_boost_" + when]["rise_fs"]
        for name, bank, keys in (
            ("tx", "drivers", range(64)),
            ("assist", "leaves", [f"f{i}" for i in cone]),
            ("rx0", "receivers", [0]),
        ):
            for i in keys:
                changed[name].extend(differences(on[bank][i], off[bank][i]))
    return {k: magnitude(v) for k, v in changed.items()}


def report(cases):
    base, zero = cases["base"], cases["zero"]
    null = deltas(base, zero)
    result = {"null": null["moved"], "null_still": null["still"], "clamp_changes": loading(cases)}
    for label, prefix in (("assisted", ""), ("clamped", "no_boost_")):
        a, b = (cases[prefix + k] for k in ("early", "late"))
        result[label] = deltas(a, b)
    return result


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("--from-dir", type=Path, default=fixture.SCRATCH)
    p.add_argument("--out", type=Path, default=fixture.SCRATCH / "results.json")
    args = p.parse_args()
    result = report(
        {c: json.loads(measure.path(c, args.from_dir).read_bytes()) for c in fixture.CASES}
    )
    args.out.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
