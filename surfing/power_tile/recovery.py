"""Keep every failing rail pair and replay the original stress witnesses at the new period."""

from math import isfinite
import re

from surfing.readout import registered, stress

KINDS = {"gates": "data", "logic_inputs": "sink"}


def pins(comp):
    if re.fullmatch(r"n\d+", comp):
        return "gates", ("t" + comp[1:], comp)
    if re.fullmatch(r"pin_xg\d+_[abc]f", comp):
        return "logic_inputs", (comp[:-1] + "t", comp)
    raise ValueError(f"unknown dual rail {comp}")


def originals():
    ref = registered.read(registered.replay.HERE / "registered-tile-stress-guards.json")
    return set(ref["recovery"])


def worst(row):
    """Choose both members of the reported worst-case pair, regardless of polarity."""
    for family in KINDS:
        pin = row["quality"][family]["max_reset"]["pin"]
        yield "n" + pin[1:] if family == "gates" else pin[:-1] + "f"


def record(work, row):
    path = work / "trace.raw"
    if registered.trace.payload_sha256(path) != row["samples_sha256"]:
        raise ValueError("changed circuit samples")
    t, s = registered.trace.read_raw(path, row["source"]["stop_ps"])
    pairs = stress.recoveries(t, s)
    keep = set(worst(row))
    if row.get("stress"):
        keep |= originals()
    for comp in sorted(keep - pairs.keys()):
        pairs[comp] = stress.witness(t, s, pins(comp)[1])
    return dict(samples_sha256=row["samples_sha256"], pairs=pairs)


def check(row, data):
    pairs = data["pairs"]
    if (
        data["samples_sha256"] != row["samples_sha256"]
        or not set(worst(row)) <= pairs.keys()
        or (row.get("stress") and not originals() <= pairs.keys())
    ):
        raise ValueError("missing or unrelated recovery measurements")
    levels = {k: [] for k in KINDS}
    depth = len(row["source"]["words"])
    for comp, report in pairs.items():
        kind, pair = pins(comp)
        rails = report["rails"]
        pulses = registered.trace.events(pair, rails)
        if (
            set(rails) != set(pair)
            or len(pulses) != depth
            or len(report["gaps"]) != depth - 1
            or any(
                len(edge["peak_v"]) != len(edge["rise_ps"])
                or not all(isfinite(v) and v >= 1.62 for v in edge["peak_v"])
                for edge in rails.values()
            )
        ):
            raise ValueError(f"missing or weak pulses on {comp}")
        for j, gap in enumerate(report["gaps"]):
            a, width, _ = pulses[j]
            b, _, value = pulses[j + 1]
            if (
                gap["after"] != j
                or not a + width < gap["time_ps"] < b
                or len(gap["volts"]) != 2
                or not all(map(isfinite, gap["volts"]))
            ):
                raise ValueError("invalid reset window")
            levels[kind].append((max(gap["volts"]), pair[0 if value else 1], j + 1, comp))

    counts = {}
    for kind, rows in levels.items():
        key = KINDS[kind]
        number = len({p for v, _, _, p in rows if v >= 0.18})
        if number:
            if row.get("first", {}).get(key, {}).get("reason") != "overlap":
                raise ValueError("missing first reset failure")
            counts[key + "_overlap"] = number
        v, pin, j, _ = max(rows)
        if row["quality"][kind]["max_reset"] != dict(volts=round(v, 5), pin=pin, pulse_index=j):
            raise ValueError(f"inconsistent maximum on {kind}")
    return counts
