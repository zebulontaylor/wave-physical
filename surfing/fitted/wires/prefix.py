"""Attribute the overlap of the first 256 products to their two driver paths."""

from hashlib import sha256
import json
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
SURF = HERE.parents[1]
BUILD = SURF.parent / "build/surfing"
sys.path[:0] = [str(SURF.parent), str(SURF.parents[1] / "wave-array/surfing")]
from surfing.drive.resize import assignments
import graph

TILE = graph.build("tile")
GATES = {n["id"]: n for n in TILE["nodes"]}
PRODUCTS = [i for i, n in GATES.items() if n["level"] == 3 and n["op"] == "sand"]
START, NEXT, STOP = 200, 1400, 2150
GUARD = 72


def route(name):
    root = BUILD / "wires" / name
    hashes = json.loads((root / "results.json").read_text())["sha256"]
    for f in ("graph.json", "rc.json"):
        if sha256((root / f).read_bytes()).hexdigest() != hashes[f]:
            raise ValueError(f"stale wire report: {f}")
    g, rc = (json.loads((root / f).read_text()) for f in ("graph.json", "rc.json"))
    drive = assignments(g, rc)
    loads = {
        i: (rc[f"n{i}"]["cap_ff"], drive[f"xg{i}"][1] if i in GATES else 1)
        for i in [*TILE["inputs"], *GATES]
    }
    return loads, hashes


def read(path):
    """Read only complete records ending at a fixed cut in the first two launches."""
    with path.open("rb") as f:
        for line in f:
            if line.startswith(b"Variables:"):
                break
        ids = {}
        for line in f:
            if line.startswith(b"Binary:"):
                break
            ids[line.decode().split()[1].removeprefix("v(").removesuffix(")")] = len(ids)
        start = f.tell()
    if not ids or "clk" not in ids:
        raise ValueError("missing binary trace header")
    count = (path.stat().st_size - start) // (8 * len(ids))
    data = np.memmap(path, mode="r", dtype="f8", offset=start, shape=(count, len(ids)))
    stamps = data[:, 0] * 1e12
    end = int(np.searchsorted(stamps, STOP)) + 1
    if end > count or ids["time"] != 0 or not np.all(np.diff(stamps[:end]) > 0):
        raise ValueError("missing trace prefix")
    h = sha256("\n".join(ids).encode())
    h.update(data[:end])
    bounds = [int(np.searchsorted(stamps, t)) for t in (START, NEXT)] + [end]

    def pulse(pin, second=False):
        a, b = bounds[int(second) : int(second) + 2]
        volts = data[a:b, ids[pin]]
        times = stamps[a:b]
        changes = np.flatnonzero(np.diff(volts >= 0.9))
        marks = [
            float(times[k] + (0.9 - volts[k]) * (times[k + 1] - times[k]) / (volts[k + 1] - volts[k]))
            for k in changes
        ]
        if volts[0] >= 0.9 or len(marks) > 2:
            raise ValueError(f"unexpected crossings at {pin}")
        return float(volts.max()), *marks

    clk = data[:end, ids["clk"]]
    i = np.flatnonzero((clk[1:] >= 0.9) & (clk[:-1] < 0.9))
    roots = stamps[i] + (0.9 - clk[i]) * (stamps[i + 1] - stamps[i]) / (clk[i + 1] - clk[i])
    if len(i) != 2 or not np.allclose(roots, [START, NEXT], atol=0.01):
        raise ValueError("unexpected launch schedule")
    return pulse, h.hexdigest()


def branch(gate, pin):
    b2 = GATES[gate]["args"][pin]
    (b1,) = GATES[b2]["args"]
    (tx,) = GATES[b1]["args"]
    return tx, b1, b2


def measure(pulse):
    paths = {}
    for gate in PRODUCTS:
        for pin in (0, 1):
            tx, a, b = path = branch(gate, pin)
            net = f"pin_xg{gate}_{'ab'[pin]}"
            _, start, end = pulse(net + "f")
            later = pulse(net + "t", True)
            nodes = [f"f{tx}", f"n{tx}", f"pin_xg{a}_af", f"n{a}", f"pin_xg{b}_af", f"n{b}"]
            t = [pulse(s)[1] for s in nodes]
            parts = [
                t[0],
                t[1] - t[0],
                t[3] - t[2],
                t[5] - t[4],
                (t[2] - t[1]) + (t[4] - t[3]) + (start - t[5]),
            ]
            paths[gate, pin] = dict(
                path=path, parts=parts, rise=start, fall=end, next=later[1] if len(later) > 1 else None
            )
    return paths


def overlap(a, b):
    return min(a["fall"], b["fall"]) - max(a["rise"], b["rise"])


def inspect(paths, pulse, loads):
    weak = []
    gaps = []
    widen = {}
    for gate in PRODUCTS:
        a, b = sorted((paths[gate, 0], paths[gate, 1]), key=lambda p: p["rise"])
        common = overlap(a, b)
        peak = pulse(f"n{gate}")[0]
        for p in (a, b):
            need = b["rise"] + GUARD - p["fall"]
            if need > 0:
                driver = p["path"][-1]
                widen[driver] = max(widen.get(driver, 0), round(need, 3))
        if a["next"] and b["next"]:
            gaps.append(min(a["next"], b["next"]) - max(a["fall"], b["fall"]))
        if peak >= 1.62:
            continue
        skew = [round(y - x, 3) for x, y in zip(a["parts"], b["parts"])]
        weak.append(
            dict(
                id=gate,
                early=a["path"],
                late=b["path"],
                early_wire_ff=[round(loads[i][0], 3) for i in a["path"]],
                late_wire_ff=[round(loads[i][0], 3) for i in b["path"]],
                skew_ps=skew,
                early_width_ps=round(a["fall"] - a["rise"], 3),
                overlap_ps=round(common, 3),
                peak_v=round(peak, 4),
            )
        )
    return dict(
        products=len(PRODUCTS),
        weak=weak,
        extension_by_driver_ps=widen,
        stronger_than_x1=[i for i in widen if loads[i][1] > 1],
        next_pairs=len(gaps),
        min_gap_ps=round(min(gaps), 3) if gaps else None,
    )


def later_xor(pulse):
    # Both inputs are full swings on the first word. Separate the timing
    # difference at the previous stage from delays through its two cells.
    pins = []
    for pin, i in zip("ab", GATES[1086]["args"]):
        args = [pulse(f"pin_xg{i}_{c}f") for c in "ab"[: len(GATES[i]["args"])]]
        last = max(p[1] for p in args)
        peak, start, end = pulse(f"pin_xg1086_{pin}f")
        pins.append(
            dict(
                driver=i,
                peak_v=round(peak, 4),
                rise=round(start, 3),
                fall=round(end, 3),
                enabled_ps=round(last, 3),
                delay_to_sink_ps=round(start - last, 3),
            )
        )
    return dict(pins=pins, overlap_ps=round(overlap(*pins), 3), peak_v=round(pulse("n1086")[0], 4))


def features(path, loads, taps):
    tx, a, b = path
    c0, _ = loads[tx]
    c1, s1 = loads[a]
    c2, s2 = loads[b]
    return [1, c0, c1 / s1, 1 - 1 / s1, c2 / s2, 1 - 1 / s2, taps[a] - taps[tx], taps[b] - taps[a]]


def fit(paths, loads, taps):
    # Hold out both second banks. No branch in those banks shares a TX
    # or either buffer with any of the training examples.
    x, y = [], []
    for p in paths.values():
        tx = p["path"][0]
        if tx // 16 % 2 == 0:
            x.append(features(p["path"], loads, taps))
            y.append([p["rise"] - taps[tx], p["fall"] - p["rise"]])
    beta, _, rank, _ = np.linalg.lstsq(x, y, rcond=None)
    if rank != len(x[0]):
        raise ValueError("singular fit")
    constant = np.zeros_like(beta)
    constant[0] = np.mean(y, axis=0)
    return beta, constant


def project(beta, loads, taps, gates):
    def pin(path):
        delay, width = features(path, loads, taps) @ beta
        t = float(delay) + taps[path[0]]
        return dict(rise=t, fall=t + float(width))

    return {i: overlap(pin(branch(i, 0)), pin(branch(i, 1))) for i in gates}


def score(pred, paths, weak):
    error = [v - overlap(paths[i, 0], paths[i, 1]) for i, v in pred.items()]
    flagged = {i for i, v in pred.items() if v < GUARD}
    return dict(
        joins=len(pred),
        mae_ps=round(float(np.mean(np.abs(error))), 3),
        min_error_ps=round(min(error), 3),
        max_error_ps=round(max(error), 3),
        caught=sorted(flagged & weak),
        missed=sorted(weak - flagged),
        false_alarms=sorted(flagged - weak),
    )


def clock(name, hashes):
    data = (SURF / f"tree/{name}.json").read_bytes()
    model = json.loads(data)
    if model["corner"] != "tt" or any(
        hashes[k] != model["sha256"][k] for k in ("graph.json", "routed.spef")
    ):
        raise ValueError(f"unmatched tree {name}")
    taps = {i: model["edges"][f"f{i}"]["rise_ps"][0] for i in range(448)}
    weak = [i for i in taps if model["edges"][f"f{i}"]["peak_v"][0] < 1.62]
    return taps, dict(sha256=sha256(data).hexdigest(), weak_first_448=weak)


if __name__ == "__main__":
    run = BUILD / "extracted/spines_sized_tt"
    pulse, h = read(run / "trace.raw")
    loads, hashes = route("spines")
    paths = measure(pulse)
    result = inspect(paths, pulse, loads)
    result["xor1086"] = later_xor(pulse)
    result["source"] = dict(
        prefix_sha256=h,
        run_sha256=sha256((run / "run.sp").read_bytes()).hexdigest(),
        rc_sha256=hashes["rc.json"],
    )
    taps = {i: pulse(f"f{i}")[1] for i in range(448)}
    beta, constant = fit(paths, loads, taps)
    test = [i for i in PRODUCTS if all(branch(i, p)[0] // 16 % 2 for p in (0, 1))]
    weak = {row["id"] for row in result["weak"]} & set(test)
    proxy, ref = clock("spines_boost", hashes)
    result["fit"] = dict(
        coefficients=beta.round(6).tolist(),
        equal_branches=score(project(constant, loads, taps, test), paths, weak),
        live=score(project(beta, loads, taps, test), paths, weak),
        spines_boost=dict(**ref, **score(project(beta, loads, proxy, test), paths, weak)),
    )
    local, hashes = route("local_spines")
    taps, ref = clock("local_spines_boost_taper", hashes)
    pred = project(beta, local, taps, PRODUCTS)
    ranked = []
    for i in sorted(pred, key=pred.get)[:12]:
        a, b = sorted(
            [branch(i, p) for p in (0, 1)],
            key=lambda path: taps[path[0]] + features(path, local, taps) @ beta[:, 0],
        )
        ranked.append(dict(id=i, early=a, late=b, overlap_ps=round(pred[i], 3)))
    result["local_spines_boost_taper"] = dict(
        **ref,
        rc_sha256=hashes["rc.json"],
        below_guard=sum(t < GUARD for t in pred.values()),
        lowest=ranked,
    )
    print(json.dumps(result, indent=2))
