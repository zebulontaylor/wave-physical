"""Normalize TT VDD energy by completed items, then split occupied clock windows."""

import gzip
from hashlib import sha256
from math import fsum, isfinite
from struct import iter_unpack

from surfing.fec import activity
from surfing.fec.streams import require
from surfing.matched_power.energy import save_current
from surfing.readout.replay import roots
from surfing.reference.measure import energy
from surfing.tile import trace


def stats(row, t, current):
    src = row["source"]
    words, period = src["words"], src["period_ps"]
    n, k = row["useful"], row["cycles"]
    drain = max(3, k)
    require(0 < k < n and len(words) == n+drain and words[n:] == [words[n-1]]*drain,
            "wrong capture or drain")
    require(len(t) == len(current) == row["samples"] and t[0] == 0
            and all(map(isfinite, (*t, *current))) and abs(t[-1] - src["stop_ps"]) <= .001
            and all(0 < b-a <= row["step_ps"]+.001 for a, b in zip(t, t[1:]))
            and t[-1] > roots(row)[-1] + period, "incomplete current trace")
    volts = row["supply_v"]
    pieces = energy(t, current, volts, [*roots(row), roots(row)[-1]+period])
    cycles = pieces["root_intervals_pj"]
    tail = cycles.pop()
    total = -volts*fsum((y-x)*(a+b)/2 for x, y, a, b in zip(t, t[1:], current, current[1:]))
    require(abs(total-pieces["supply_energy_pj"]) < 1e-6, "partition changed integral")
    other = activity.intervals(row, t, current)
    require(other[:-1] == [pieces["before_first_edge_pj"], *cycles[:-1]]
            and abs(other[-1] - cycles[-1] - tail) < 2e-6, "root integrals disagree")

    def window(first, changed=False):
        indices = [i for i in range(first, n) if not changed or words[i] != words[i-1]]
        if not indices:
            return None
        mean = fsum(cycles[i] for i in indices)/len(indices)
        return dict(indices=indices, mean_pj=round(mean, 6), mean_mw=round(1000*mean/period, 6))

    return dict(**pieces, tail_pj=tail, burst_pj_per_item=round(total/n, 6),
                burst_mean_mw=round(1000*total/t[-1], 6), peak_sample_mw=round(-1000*volts*min(current), 6),
                occupied=window(k), occupied_changed=window(k, True), common=window(max(3, k)),
                common_changed=window(max(3, k), True))


def record(row, raw, target):
    require(trace.payload_sha256(raw) == row["samples_sha256"], "different sampled payload")
    t, s = trace.read_raw(raw, row["source"]["stop_ps"])
    current = s["i(vdd)"]
    return dict(samples_sha256=row["samples_sha256"], energy=stats(row, t, current),
                iv_sha256=save_current(target, t, current))


def verify(row, saved, source):
    data = gzip.decompress(source.read_bytes())
    require(sha256(data).hexdigest() == saved["iv_sha256"]
            and row["samples_sha256"] == saved["samples_sha256"], "different IV trace")
    result = stats(row, *zip(*iter_unpack("<dd", data)))
    require(result == saved["energy"], "different measured energy")
    return result
