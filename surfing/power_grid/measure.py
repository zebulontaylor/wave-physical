"""Read the connected-grid transient, then compare against the ideal-source trace."""

from argparse import ArgumentParser
import json
from pathlib import Path

import numpy as np

from surfing.compact_rc.dot import measure
from surfing.folded_rc.run import aperture
from surfing.padfree.run import qualify, summary
from surfing.power_grid.connected import BASE, ROUTE, TECH, design
from surfing.power_grid.grid import circuit, read_grid, solve, technology
from surfing.tile.trace import edges, payload_sha256, read_raw


def weights(t, start, end):
    """Trapezoidal weights for a time average, with linear interpolation at the edges."""
    if not t[0] <= start < end <= t[-1] or np.any(np.diff(t) <= 0):
        raise ValueError("invalid trace or integration interval")
    left = np.maximum(t[:-1], start)
    right = np.minimum(t[1:], end)
    length = np.maximum(0, right-left)/(end-start)
    slope = ((left+right)/2-t[:-1])/np.diff(t)
    return np.r_[length*(1-slope), 0] + np.r_[0, length*slope]


def replay(loads, residual, windows, ref_mv):
    """Hold measured per-tap average currents fixed while varying the grid."""
    grids, cells, die, _ = read_grid(ROUTE)
    tech = technology(TECH.parent)
    currents = {}
    for net, sign in (("VDD", -1), ("VSS", 1)):
        # Mirrored neighbors can share one physical tap. Count it only once.
        currents[net] = {tap: sign*(windows @ residual[tap]) for tap in set(loads[net].values())}
    result = {}
    for case, widen in (("control", []), ("die", []), ("die_wide5", ["met5"]),
                        ("die_wide4", ["met4"]), ("die_wide45", ["met4", "met5"])):
        loop = np.zeros_like(ref_mv)
        ratios = {}
        for net, grid in grids.items():
            edges, ends, pins = circuit(grid, cells, net, die, tech, case != "control", widen)
            taps = {loads[net][n]: p for n, p in pins.items()}
            for j in range(len(windows)):
                draws = {tap: series[j] for tap, series in currents[net].items()}
                loss, flow = solve(edges, ends["met4"]+ends["met5"], taps, draws, signed=True)
                loop[j] += [loss[loads[net][n]] for n in cells]
                for (_, _, layer, _, limit), ma in zip(edges, flow, strict=True):
                    ratios[layer] = max(ratios.get(layer, 0), ma/limit)
        if case == "control" and not np.allclose(loop, ref_mv, rtol=0, atol=1e-6):
            raise ValueError("power grid replay disagrees with ngspice")
        result[case] = dict(max_mean_loss_mv=round(float(loop.max()), 5),
                            max_ratio={k: round(v, 6) for k, v in ratios.items()})
    return result


def rails(source, time, traces, loads, branches, vdd, *, project=False):
    """Reconstruct each branch current from the two saved endpoint voltages."""
    t = np.array(time)
    period, start = source["period_ps"], source["rise_ps"]
    windows = np.stack([weights(t, start+j*period, start+(j+1)*period)
                        for j in range(len(source["words"]))])
    volts = {n: np.array(v) for n, v in traces.items() if n.startswith("pg_")}
    volts.update({"0": np.zeros(len(t)), "vdd": np.full(len(t), vdd)})
    residual = {n: np.zeros(len(t)) for n in volts}
    dissipation = np.zeros(len(t))
    maxima = {}
    above = {}
    for a, b, layer, r, limit in branches:
        ma = (volts[a]-volts[b])*1000/r
        residual[a] += ma
        residual[b] -= ma
        dissipation += ma*ma*r
        by_period = np.abs(windows @ ma)
        j = int(np.argmax(by_period))
        ratio = by_period[j]/limit
        if ratio > 1:
            above[layer] = above.get(layer, 0)+1
        if layer not in maxima or ratio > maxima[layer]["ratio"]:
            maxima[layer] = dict(ratio=float(ratio), ma=round(float(by_period[j]), 6),
                                 limit_ma=round(limit, 6), period=j, endpoints=[a, b])
    for row in maxima.values():
        row["ratio"] = round(row["ratio"], 6)

    # At a load the residual is the cell current drawn from or returned to
    # its pin. Every interior wire node without a load must balance.
    pins = {p for names in loads.values() for p in names.values()}
    internal = [n for n in residual if n.startswith("pg_") and n not in pins]
    kcl = max(np.max(np.abs(residual[n])) for n in internal)
    measured = -1000*np.array(traces["i(vdd)"])
    feed_error = np.max(np.abs(residual["vdd"]-measured))
    if max(kcl, feed_error) > 1e-5:
        raise ValueError(f"power network current imbalance {kcl}, {feed_error} mA")
    net_uw = sum(residual[n]*(volts[n]-(vdd if "_vdd_" in n else 0))*1000 for n in pins)
    if not np.allclose(net_uw, dissipation, rtol=1e-6, atol=1e-5):
        raise ValueError("rail power imbalance")

    cells = list(loads["VDD"])
    droop = np.stack([vdd-volts[loads["VDD"][n]] for n in cells])*1000
    rise = np.stack([volts[loads["VSS"][n]] for n in cells])*1000
    active = np.flatnonzero(t >= start)

    def worst(array):
        row, col = np.unravel_index(np.argmax(array[:, active]), (len(cells), len(active)))
        index = active[col]
        return dict(cell=cells[row], mv=round(float(array[row, index]), 5),
                    time_ps=round(float(t[index]), 3),
                    vdd_loss_mv=round(float(droop[row, index]), 5),
                    vss_rise_mv=round(float(rise[row, index]), 5))

    loop = droop+rise
    spatial = np.ptp(loop, axis=0)
    k = active[np.argmax(spatial[active])]
    averages = windows @ loop.T
    report = dict(max_loss=worst(loop), max_vdd_loss=worst(droop), max_vss_rise=worst(rise),
                max_spread_mv=round(float(spatial[k]), 5), spread_time_ps=round(float(t[k]), 3),
                period_max_mean_loss_mv=averages.max(axis=1).round(5).tolist(),
                current_ma=(windows @ measured).round(6).tolist(),
                max_sample_ma=round(float(max(measured)), 6),
                grid_energy_pj=round(float(weights(t, 0, t[-1]) @ dissipation)*t[-1]*1e-6, 6),
                interior_kcl_error_ma=float(f"{kcl:.3g}"),
                vdd_feed_error_ma=float(f"{feed_error:.3g}"),
                max_period_ratios=maxima, branches_over_limit=above)
    if project:
        report["fixed_current_replay"] = replay(loads, residual, windows, averages)
    return report


def compare_edges(d, t, signals, baseline):
    ref = json.loads(BASE.read_text())
    if payload_sha256(baseline) != ref["samples_sha256"]:
        raise ValueError("wrong ideal comparison")
    old_t, old = read_raw(baseline, ref["source"]["stop_ps"])
    result = {}
    for group, pins in (("assist", [pin for bank in d["pins"]["leaves"] for pin in bank]),
                        ("q", d["pins"]["q"])):
        changes, unmatched = [], []
        for pin in pins:
            before, after = edges(old_t, old[pin], .9), edges(t, signals[pin], .9)
            for key in (("rise_ps",) if group == "assist" else ("rise_ps", "fall_ps")):
                if len(before[key]) != len(after[key]):
                    unmatched.append(pin)
                    continue
                for i, (a, b) in enumerate(zip(before[key], after[key], strict=True)):
                    changes.append((round(b-a, 3), pin, key, i, a, b))
        row = dict(matched=len(changes), count_mismatch=unmatched)
        if changes:
            row.update(minimum=min(changes), maximum=max(changes),
                       median_ps=round(float(np.median([x[0] for x in changes])), 3))
        result[group] = row
    return result


def run(dest, baseline):
    d, loads, branches = design()
    r = measure(d, dest)
    r["fixed_read_ps"] = r.pop("carry_read_ps")
    qualify(r)
    record = summary(r)
    record.update(aperture(d, dest, 2000))
    t, signals = read_raw(dest/"trace.raw", d["source"]["stop_ps"])
    record["supplies"] = rails(d["source"], t, signals, loads, branches, d["supply_v"], project=True)
    record["edge_changes"] = compare_edges(d, t, signals, baseline)
    return record


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("ideal_trace", type=Path)
    args = parser.parse_args()
    record = run(args.dest, args.ideal_trace)
    print(json.dumps(record, indent=2, allow_nan=False))
    raise SystemExit(record["verdict"] != "pass")
