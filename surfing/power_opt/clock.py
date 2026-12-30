"""Select a low-energy root pulse on training words and check it at the same read on new data."""

import argparse
import gzip
from hashlib import sha256
import json
from math import ceil, fsum
from pathlib import Path
from struct import iter_unpack

from surfing.compile import check, emit
from surfing.extracted.run import simulate, stage
from surfing.matched_power.energy import save_current
from surfing.power_grid.current import integrate
from surfing.tile.trace import read_raw


def supply(row, t, current):
    source = row["source"]
    n = len(source["words"])
    root, period = source["rise_ps"], source["period_ps"]
    first = ceil(row["read_ps"]/period)
    a, b = root + first*period, root + n*period
    vdd = row["supply_v"]
    total = -vdd * fsum((j-i)*(x+y)/2 for i, j, x, y in zip(t, t[1:], current, current[1:]))
    if (t[0] != 0 or abs(t[-1]-source["stop_ps"]) > .001 or len(t) != row["samples"]
            or any(not 0 < y-x <= row["step_ps"]+.001 for x, y in zip(t, t[1:]))
            or round(total, 6) != row["energy_pj"]):
        raise ValueError("inconsistent supply trace")
    return dict(peak_mw=round(-vdd*min(current)*1000, 6),
                mean_mw=round(1000*total/t[-1], 6), active_start=first,
                active_pj=round(-vdd*integrate(t, current, a, b)/(n-first), 6) if first < n else None)


def replay(folder, row):
    data = gzip.decompress((folder/row["iv_file"]).read_bytes())
    if sha256(data).hexdigest() != row["iv_sha256"]:
        raise ValueError("different supply samples")
    result = supply(row, *zip(*iter_unpack("<dd", data)))
    if any(row[k] != v for k, v in result.items()):
        raise ValueError("different power measurement")


def report(d, work, read, *, archive=False):
    """Retain the full electrical veto even when every Q bit is correct."""
    row = check.measure(d, work, read)
    t, s = read_raw(work/"trace.raw", row["source"]["stop_ps"])
    result = {k: row[k] for k in ("graph_sha256", "deck_sha256", "samples_sha256",
                                  "includes_sha256", "samples", "ngspice", "read_ps", "source",
                                  "supply_v", "temperature_c", "corner", "step_ps", "data_offset_ps",
                                  "verdict", "errors", "energy_pj")}
    result.update(supply(row, t, s["i(vdd)"]))
    if archive:
        path = work.with_suffix(".iv.gz")
        result.update(iv_file=path.name, iv_sha256=save_current(path, t, s["i(vdd)"]))
        replay(path.parent, result)
    q = row["q"]
    result.update(quality={k: [v["observed_rises"], v["expected_rises"],
                                v["min_peak"] and v["min_peak"]["volts"],
                                v["max_reset"] and v["max_reset"]["volts"]]
                           for k, v in row["quality"].items()},
                  timing_width_ps=row["quality"]["timing"]["width_ps"],
                  min_overlap_gap_ps={k: v["ps"] for k, v in row["inputs_at_half_supply"].items()},
                  q_margin_ps=q.get("margin_ps"), q_bits=row["coverage"]["q_bits"],
                  q_errors=sum(s["bad_bits"] for s in q["samples"]) if "samples" in q else None,
                  spef_sha256=row["annotation"].get("spef_sha256"))
    return result


def choose(rows):
    passing = [high for high, row in rows.items() if row["verdict"] == "pass" and not row["errors"]]
    if not passing:
        raise ValueError("no passing pulse in the training set")
    return min(passing, key=lambda h: (rows[h]["energy_pj"], -int(h)))


def sweep(graph, train, holdout, read, highs, out, *, route=None, lef=None, reuse=False):
    if len(train) < 4 or len(holdout) < 4 or {w for w, _ in train} & {w for w, _ in holdout}:
        raise ValueError("need two disjoint bursts with at least four words each")
    if route and lef:
        raise ValueError("a different library needs a new physical route")
    base = emit.PERIOD_PS["tt"]//2
    prefix = lef.stem if lef else "route" if route else "ideal"

    def trial(high, held):
        rows = holdout if held else train
        kwargs = {} if high == base else dict(high_ps=high)
        if lef:
            from surfing.compile_energy.profile import alternate
            d = alternate(graph, rows, lef, **kwargs)
        else:
            d = emit.layout(emit.design(graph, rows, **kwargs), route)
        dest = out / (prefix + str(high) + ("_holdout" if held else ""))
        if not reuse:
            stage(d, dest)
            simulate(dest)
        return report(d, dest, read, archive=held)

    training = {str(h): trial(h, False) for h in sorted({base, *highs}, reverse=True)}
    if training[str(base)]["verdict"] != "pass":
        raise ValueError("default pulse failed on training")
    selected = choose(training)
    test = {str(h): trial(h, True) for h in sorted({base, int(selected)}, reverse=True)}
    passed = all(row["verdict"] == "pass" for row in test.values())
    return dict(name=graph["name"], profile=lef.stem if lef else "folded",
                route=route.name if route else None, baseline_ps=base, selected_ps=int(selected),
                train=training, holdout=test, passed=passed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("graph", type=Path)
    parser.add_argument("train", type=Path)
    parser.add_argument("holdout", type=Path)
    parser.add_argument("--read", type=float, required=True)
    parser.add_argument("--high", type=int, nargs="+", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--reuse", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--route", type=Path)
    mode.add_argument("--lef", type=Path)
    args = parser.parse_args()
    result = sweep(json.loads(args.graph.read_bytes()), emit.vectors(args.train),
                   emit.vectors(args.holdout), args.read, args.high, args.out,
                   route=args.route, lef=args.lef, reuse=args.reuse)
    print(json.dumps(result, indent=2, allow_nan=False))
    raise SystemExit(int(not result["passed"]))
