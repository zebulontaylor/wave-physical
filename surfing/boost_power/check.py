"""Reintegrate signed current, compare matched decks and track launch phase motion."""

from argparse import ArgumentParser
import gzip
from hashlib import sha256
import json
from math import fsum, isfinite
from pathlib import Path
from statistics import median
from struct import iter_unpack
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.power_grid.current import integrate
from surfing.routed_tracking import compare, fixture
from surfing.tile.measure import expected
from surfing.tile.run import graph


REFERENCES = {
    "standard": "folded_rc/evidence/routed_tt680.json",
    "carry": "folded_rc/evidence/routed_carry680.json",
    "challenge": "rc_crosscheck/tt680/challenge_distributed.json",
    "early": "relay_trim/evidence/fixed_original_early.json",
    "late": "relay_trim/evidence/fixed_original_late.json",
    "ff": "routed_pvt/folded_dot_ff.json",
    "ss": "routed_pvt/folded_dot_ss.json",
}


def energy(row, path, *, occupied=False):
    """Check the full integral and optionally return mean energy after filling the dot."""
    data = gzip.decompress(path.read_bytes())
    if sha256(data).hexdigest() != row["iv_sha256"] or len(data) != row["samples"] * 16:
        raise ValueError(f"Current mismatch for {path}")
    t, current = zip(*iter_unpack("<dd", data))
    src = row["source"]
    start = row.get("audit_start_ps", 0)
    if (not all(map(isfinite, (*t, *current))) or not start <= t[0] <= start + row["step_ps"]
            or (not start and t[0] != 0) or abs(t[-1] - src["stop_ps"]) > 0.001
            or any(not 0 < b - a <= row["step_ps"] + 0.001 for a, b in zip(t, t[1:]))):
        raise ValueError(f"Bad time or current trace for {path}")
    total = -row["supply_v"] * fsum((b - a) * (x + y) / 2
                                   for a, b, x, y in zip(t, t[1:], current, current[1:]))
    mean = round(total / len(src["words"]), 6)
    if round(total, 6) != row["energy_pj"] or mean != row["energy_per_launch_pj"]:
        raise ValueError(f"Wrong supply integral for {path}")
    if occupied:
        count = len(src["words"])
        start, end = [src["rise_ps"] + j * src["period_ps"] for j in (3, count)]
        return round(-row["supply_v"] * integrate(t, current, start, end) / (count - 3), 6)
    return mean


def reduction(row, ref):
    """Require equal conditions for comparisons, even for rejected configurations."""
    if row.get("audit_start_ps", 0) != ref.get("audit_start_ps", 0):
        raise ValueError("Different integration intervals")
    for k in ("ngspice", "corner", "temperature_c", "supply_v", "step_ps", "source",
              "ramp_ps", "data_offset_ps"):
        if row[k] != ref[k]:
            raise ValueError(f"Different {k}")
    if any(g["groups"] != ref["quality"][k]["groups"] for k, g in row["quality"].items()):
        raise ValueError("Different pulse coverage")
    for k in ("resistors", "coupling_caps", "ground_caps", "spef_sha256", "graph_sha256"):
        if row["annotation"][k] != ref["annotation"][k]:
            raise ValueError(f"Different routed wire input {k}")
    for k in ("models.spice", "narrow.spice", "and.spice"):
        if row["includes_sha256"][k] != ref["includes_sha256"][k]:
            raise ValueError(f"Different model {k}")
    return round(100 * (1 - row["energy_per_launch_pj"] / ref["energy_per_launch_pj"]), 3)


def correction(a, b):
    if (a["source"] != b["source"] or a["includes_sha256"] != b["includes_sha256"]
            or a["annotation"] != b["annotation"]
            or (a["motion"]["shift_ps"], b["motion"]["shift_ps"]) != (-20, 20)):
        raise ValueError("Hold the circuit and operand stream fixed")
    g = compare.graph()
    truth = [expected(g, w) for w in a["source"]["words"]]
    ids = {"tx": range(len(g["inputs"])), "rx": g["outputs"]}
    moved = fixture.MOVED
    result = {}
    for label, count in (("injection", 1), ("spine", 1), ("tx", 64), ("rx", 10)):
        left, right = a["motion"][label], b["motion"][label]
        if count == 1:
            left, right = [left], [right]
        if len(left) != count or len(right) != count:
            raise ValueError(f"Incomplete bank {label}")
        shifts = []
        for i, (u, v) in enumerate(zip(left, right, strict=True)):
            if (len(u) != len(a["source"]["words"]) or len(u) != len(v)
                    or any(x * y <= 0 for x, y in zip(u, v))
                    or any(list(map(abs, w)) != sorted(set(map(abs, w))) for w in (u, v))):
                raise ValueError(f"Unpaired events at {label}")
            if label in ids:
                driver = ids[label][i]
                if any((x > 0) != w[driver] for x, w in zip(u, truth, strict=True)):
                    raise ValueError(f"Wrong rail at {label} {driver}")
            divisor = 1 if count == 1 else 1000
            shifts.extend(abs(abs(u[j]) - abs(v[j])) / divisor for j in moved)
        result[label] = dict(events=len(shifts), median_ps=round(median(shifts), 4),
                             max_ps=round(max(shifts), 4))
    return result


def check_pass(row):
    if row["verdict"] != "pass" or row["errors"]:
        raise ValueError("Expected a passing observation")
    src, vdd = row["source"], row["supply_v"]
    n = len(src["words"])
    for group, count in (("timing", 274), ("taps", 12), ("transmitters", 64),
                         ("gates", 242), ("logic_inputs", 534), ("receiver_inputs", 10)):
        s = row["quality"][group]
        if (s["groups"] != count or s["observed_rises"] != n * count or s["incomplete_groups"]
                or s["min_peak"]["volts"] < 0.9 * vdd or s["max_reset"]["volts"] >= 0.1 * vdd):
            raise ValueError(f"Bad pulse in {group}")
    if (len(row["handoffs"]) != n - 1 or len(row["old_arithmetic_during_tx"]) != n - 1
            or min(x["tx_lead_ps"] for x in row["handoffs"]) <= 0
            or min(row["old_arithmetic_during_tx"]) <= 0
            or min(row["min_setup_ps"], row["min_hold_ps"]) <= 0):
        raise ValueError("Failed overlap or input margin")
    at = row["fixed_read_ps"]
    if (at not in row["guarded_read_ps"] or
            not any(lo <= at - 20 and at + 20 <= hi for lo, hi in row["common_q_bands_ps"])):
        raise ValueError("Missing guarded Q band")
    truth = [graph.reference("dot4", w) for w in src["words"]]
    for j, trial in zip((-20, 0, 20), row["fixed_trials"], strict=True):
        if trial["delay_ps"] != at + j or trial["bad_bits"] or "failure" in trial:
            raise ValueError("Bad fixed trial")
        for i, (word, read) in enumerate(zip(truth, trial["reads"], strict=True)):
            stamp = src["rise_ps"] + src["period_ps"] * i + at + j
            if (read["time_ps"] != stamp or int(read["expected"], 16) != word
                    or int(read["high"], 16) != word or int(read["unknown"], 16) or read["bad_bits"]):
                raise ValueError(f"Bad result at launch {i}")


def report(root):
    rows = {}
    for path in sorted(root.glob("*.iv.gz")):
        name = path.name.removesuffix(".iv.gz")
        row = json.loads((root / f"{name}.json").read_bytes())
        measured = energy(row, path)
        test = row["test"]
        if row["verdict"] == "pass":
            check_pass(row)
        reference = HERE.parent / REFERENCES[test] if test in REFERENCES else root / f"folded_{test}.json"
        saving = ""
        if row["mode"] != "folded" and (test in REFERENCES or reference.exists()):
            ref = json.loads(reference.read_bytes())
            if ref["deck_sha256"] != row["original_deck_sha256"]:
                raise ValueError(f"Different original deck for {name}")
            value = reduction(row, ref)
            if row["verdict"] == "pass":
                saving = f"{value:.2f}%"
                if ref["verdict"] != "pass":
                    saving += " vs failed control"
        print(name, row["verdict"], measured, row["common_q_bands_ps"], saving)
        rows[name] = row
    if {"drive_early", "drive_late"} <= rows.keys():
        print(correction(rows["drive_early"], rows["drive_late"]))
    paired = ("folded_holdout", "drive_holdout")
    if all(name in rows and rows[name]["verdict"] == "pass" for name in paired):
        values = [energy(rows[name], root / f"{name}.iv.gz", occupied=True) for name in paired]
        print("holdout pJ per occupied cycle", dict(zip(paired, values, strict=True)))
    return rows


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", type=Path, default=HERE / "evidence")
    report(parser.parse_args().root)
