"""Preserve the signed VDD current and the subset powering timing cells."""

import gzip
from hashlib import sha256
from math import fsum, isclose, isfinite
from struct import iter_unpack, pack

from surfing.reference.measure import energy

CLOCK = ("spine", "surf_tap_240", "branch", "leaf")


def pack_samples(time, supply, probes):
    """Return little-endian (ps, A into Vdd, A into timing loads) samples."""
    if any(k not in probes for k in CLOCK):
        raise ValueError("incomplete clock network")
    rows = []
    for t, i, *parts in zip(time, supply, *probes.values(), strict=True):
        if abs(i + fsum(parts)) > 1e-8:
            raise ValueError("supply probes disagree with Vdd")
        clock = fsum(probes[k][len(rows)] for k in CLOCK)
        rows.append(pack("<ddd", t, i, clock))
    return b"".join(rows)


def integrate(raw, report):
    source = report["source"]
    n = len(source["words"])
    if len(raw) != 24 * report["samples"] or sha256(raw).hexdigest() != report["current_sha256"]:
        raise ValueError("changed current samples")
    t, supply, clock = zip(*iter_unpack("<ddd", raw))
    if (not all(isfinite(x) for column in (t, supply, clock) for x in column)
            or t[0] != 0 or abs(t[-1]-source["stop_ps"]) > .001
            or any(not 0 < b-a <= report["step_ps"]+.001 for a, b in zip(t, t[1:]))):
        raise ValueError("invalid sample times or values")
    edges = [source["rise_ps"] + i*source["period_ps"] for i in range(n+1)]
    if t[-1] <= edges[-1]:
        raise ValueError("missing final complete launch interval")
    vdd = report["supply_v"]
    draws = {}
    for label, current in (("total", supply), ("clock", [-a for a in clock])):
        partition = energy(t, current, vdd, edges)
        total = partition["supply_energy_pj"]
        if label == "total" and total != report["energy_pj"]:
            raise ValueError("integral disagrees with measurement")
        direct = -vdd*fsum((b-a)*(x+y)/2 for a, b, x, y in
                           zip(t, t[1:], current, current[1:]))
        if not isclose(total, direct, abs_tol=.000001):
            raise ValueError("energy changed after splitting clock intervals")
        cycles = partition["root_intervals_pj"]
        draws[label] = dict(initial_pj=partition["before_first_edge_pj"],
                            cycles_pj=cycles[:-1], tail_pj=cycles[-1],
                            burst_pj=total, per_launch_pj=round(direct/n, 6))
    return draws


def save(folder, report, time, supply, probes):
    raw = pack_samples(time, supply, probes)
    report["current_sha256"] = sha256(raw).hexdigest()
    report["energy"] = integrate(raw, report)
    # All probes see the same supply. Positive current flows into the cells.
    vdd = report["supply_v"]
    family = {k: round(vdd*fsum((b-a)*(x+y)/2 for a, b, x, y in
                                zip(time, time[1:], values, values[1:])), 6)
              for k, values in probes.items()}
    if not isclose(sum(family.values()), report["energy_pj"], abs_tol=1e-5):
        raise ValueError("family integrals do not account for Vdd")
    report["family_pj"] = family
    (folder/"current.iv.gz").write_bytes(gzip.compress(raw, mtime=0))
