"""Direction-aware corridor sharing. No detailed tracks or coupling partners are known."""

from collections import Counter, defaultdict
from math import fsum, log1p

from surfing.compact_repairs.guides import expand
from .model import SCALES


def segment(bins, layer, a, b, fixed, pitch):
    """Give each of the two possible L bends half the point-to-point demand."""
    left, right = min(a, b), max(a, b)
    while left < right:
        index = left//pitch
        end = min((index+1)*pitch, right)
        key = (index, fixed//pitch, layer) if layer % 2 else (fixed//pitch, index, layer)
        bins[key] += (end-left)/2
        left = end


def demand(layout, row, boxes, pitch):
    """Distribute one wire's estimated length across occupied layer/grid bins."""
    bins = defaultdict(float)
    if boxes is not None:
        clipped = [(a,b,c//pitch*pitch,d//pitch*pitch,z) for a,b,c,d,z in boxes]
        _, steps = expand(clipped, pitch)
        for key in sorted(steps):
            bins[key] = pitch
    if not bins:
        x, y = layout.pin(row["driver"])
        for pin in row["sinks"]:
            a, b = layout.pin(pin)
            segment(bins, 3, x, a, y, pitch)
            segment(bins, 2, y, b, a, pitch)
            segment(bins, 2, y, b, x, pitch)
            segment(bins, 3, x, a, b, pitch)
    # Renormalization avoids counting a shared trunk once per sink.
    scale = (1000*row["length_um"]/pitch)/sum(bins.values())
    return {key:length*scale for key, length in bins.items()}


def sharing(layout, rows, boxes=None, pitch=6900):
    """Length-weighted count of other tracks in a parallel corridor."""
    demand_by_net = {}
    total = Counter()
    for net, row in rows.items():
        bins = demand(layout, row, None if boxes is None else boxes[net], pitch)
        demand_by_net[net] = bins
        total.update(bins)
    for net, bins in demand_by_net.items():
        rows[net]["parallel_demand"] = fsum(w*(total[key]-w) for key,w in bins.items())/sum(bins.values())


def family(label):
    if label in ("transmitter", "logic"):
        return label
    if label in ("leaf", "tap", "ladder", "branch"):
        return "timing"
    return "boundary"


def partition(row, calibration):
    """Estimate incident, full-count mutual C. It is already included in wire C."""
    a, b = calibration[family(row["class"])]
    share = min(1., max(0., a+b*log1p(row["parallel_demand"])))
    cap = row["cap_ff"]
    row.update(coupling_ff=share*cap, ground_ff=(1.-share)*cap,
               wire_rc_ps=row["max_res_ohm"]*cap/1000,
               relative_load=cap/SCALES[row["class"]])


def diagnose(rows, pairs, model, count):
    """Keep sorted witnesses for each risk. Flags are screens, not electrical verdicts."""
    if count < 1:
        raise ValueError("expected a positive limit count")
    for row in rows.values():
        partition(row, model)
        row["flags"] = []
        if row["relative_load"] >= 1:
            row["flags"].append("high_load")
        if row.get("detour_um", 0.) > 0:
            row["flags"].append("detour")

    def rank(key, flag, names):
        selected = sorted(names, key=lambda n:(-rows[n][key], n))[:count]
        if flag:
            for n in selected:
                rows[n]["flags"].append(flag)
        return [dict(net=n, value=rows[n][key], kind=rows[n]["class"]) for n in selected]

    diff = sorted(((abs(rows[t]["cap_ff"]-rows[n]["cap_ff"]), t, n)
                   for t,n in pairs.items()), key=lambda x:(-x[0], x[1]))[:count]
    for _, t, n in diff:
        if rows[t]["cap_ff"] != rows[n]["cap_ff"]:
            rows[max((t,n), key=lambda k:rows[k]["cap_ff"])]["flags"].append("pair_tail")
    driven = [n for n,r in rows.items() if r["class"] in ("logic", "transmitter")]
    pulses = [n for n,r in rows.items() if r["class"] in ("leaf", "tap", "ladder", "branch")]
    return dict(relative_load=rank("relative_load", None, rows),
                data_ff=rank("cap_ff", "data_tail", driven),
                timing_ff=rank("cap_ff", "timing_tail", pulses),
                length_um=rank("length_um", "long", rows),
                coupling_ff=rank("coupling_ff", "coupling", rows),
                parallel_demand=rank("parallel_demand", "shared", rows),
                wire_rc_ps=rank("wire_rc_ps", "wire_rc", rows),
                detour_um=rank("detour_um", None, [n for n,r in rows.items() if r.get("detour_um",0.) > 0]),
                imbalance_ff=[dict(true=t, false=n, value=delta) for delta,t,n in diff])
