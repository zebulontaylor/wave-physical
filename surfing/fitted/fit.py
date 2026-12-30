"""Fit load-specific phase curves and a bounded per-pin skew correction."""

from bisect import bisect_right
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
BUILD = SURF.parent / "build/surfing/fitted"
sys.path.insert(0, str(SURF))
from fitted.measure import cases


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def write(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")


def key(row):
    return row["op"], row["pattern"], row["fanout"]


def predict(row, phase, pin, skew):
    grid = row["phase_ps"]
    if phase is None or phase < grid[0] or phase > grid[-1]:
        result = [row["unassisted_ps"], row["unassisted_width_ps"]]
    else:
        j = min(bisect_right(grid, phase), len(grid)-1)
        f = (phase-grid[j-1]) / (grid[j]-grid[j-1])
        result = [v[j-1] + f*(v[j]-v[j-1]) for v in (row["delay_ps"], row["width_ps"])]
    if pin != -1 and "skew_limit_ps" in row:
        s = min(skew, row["skew_limit_ps"])
        result[0] += row["delay_per_ps"][pin]*s
        result[1] += row["width_per_ps"][pin]*s
    return result


def fit_row(base, events, clip):
    # The isolated pulse checks remain independent constraints.
    row = {k:base[k] for k in ("op", "pattern", "fanout", "min_overlap_ps", "recovery_ps",
                                "width_test_ps", "width_pass")}
    unassisted, = [r for r in events if r["phase"] is None]
    row.update(unassisted_ps=round(unassisted["delay"],3),
               unassisted_width_ps=round(unassisted["width"],3))
    samples = [r for r in events if r["phase"] is not None and r["early"] == -1]
    for signal in ("phase", "delay", "width"):
        row[signal+"_ps"] = [round(r[signal], 3) for r in samples]
    if any(x >= y for x, y in zip(row["phase_ps"], row["phase_ps"][1:])):
        raise ValueError(f"non-monotone phase grid {key(base)}")
    if row["op"] == "sbuf":
        return row
    # The ±100 ps cases are held out. Fit through zero so aligned arrivals
    # always reproduce the measured curve. Pin order matters in the transistor stack.
    delay, width = [], []
    for pin in range(len(base["pattern"])):
        xx = dx = wx = 0
        for r in events:
            if r["early"] == pin and r["shift"] in (20,50) and r["valid"]:
                d, w = predict(row, r["phase"], -1, 0)
                x = min(r["skew"], clip)
                xx += x*x
                dx += x*(r["delay"]-d)
                wx += x*(r["width"]-w)
        delay.append(round(dx/xx, 6) if xx else 0)
        width.append(round(wx/xx, 6) if xx else 0)
    row.update(skew_limit_ps=clip, delay_per_ps=delay, width_per_ps=width)
    return row


def collect(base):
    corner = base["corner"]
    groups = defaultdict(list)
    for op, fo in sorted(set((row["op"], row["fanout"]) for row in base["cells"])):
        p = BUILD / corner / f"{op}_{fo}.json"
        for row, trial in zip(json.loads(p.read_text()), cases(op), strict=True):
            bits, phase, earlier, shift = trial
            if (key(row) != (op, bits, fo) or (row["phase"] is None) != (phase is None)
                    or row["early"] != earlier or row["shift"] != shift):
                raise ValueError(f"unexpected measurement in {p}: {trial}")
            groups[key(row)].append(row)
    if set(map(key,base["cells"])) != set(groups):
        raise ValueError(f"unexpected table coverage for {corner}")
    return groups


def fit(corner):
    src = SURF / f"cells/{corner}.json"
    base = json.loads(src.read_text())
    groups = collect(base)
    fitted = {k:base[k] for k in ("corner", "supply_v", "temperature_c", "model_revision",
                                 "input_width_ps", "fast_width_ps", "slew_ps", "step_ps")}
    logs = {BUILD/corner/f"{op}_{fo}.log" for op, _, fo in groups}
    versions = {p.read_text().rstrip().splitlines()[-1] for p in logs}
    if len(versions) != 1 or not next(iter(versions)).endswith(" done"):
        raise ValueError(f"incomplete or mixed simulator runs at {corner}")
    fitted["simulator"] = versions.pop().removesuffix(" done")
    fitted["source_sha256"] = {str(p.relative_to(SURF)): digest(p) for p in
           (src, SURF/"cells/dual.spice", SURF/"and.spice", SURF/"models.sha256",
            SURF/"tile/shared.py", SURF/"tile/trace.py", SURF/"cells/characterize.py",
            SURF/"sweep.py", HERE/"measure.py", HERE/"fit.py")}
    clip = round(40*base["input_width_ps"]/180)
    fitted["cells"] = [fit_row(row, groups[key(row)], clip) for row in base["cells"]]
    return fitted


if __name__ == "__main__":
    for corner in sys.argv[1:] or ("tt", "ff", "ss"):
        write(BUILD / f"{corner}.json", fit(corner))
