"""Analyze the held D and Q levels, edge alignment and supply current."""

from bisect import bisect_left, bisect_right
from collections import Counter
import json
import re

from surfing.reference import hd
from surfing.tile import run
from surfing.tile.trace import read_raw, edges, payload_sha256
from graph import reference


def band(time, volts, stamp, vdd):
    """Return the 10/90% level and the sampled interval where it stays valid."""
    j = bisect_left(time, stamp)
    if j == 0 or j == len(time):
        raise ValueError(f"sample at {stamp} ps is outside the trace")
    high = volts[j] >= vdd/2

    def valid(index):
        return volts[index] >= .9*vdd if high else volts[index] <= .1*vdd

    if not valid(j-1) or not valid(j):
        return None, stamp, stamp
    left, right = j-1, j
    while left and valid(left-1):
        left -= 1
    while right+1 < len(volts) and valid(right+1):
        right += 1
    return int(high), time[left], time[right]


def energy(time, current, vdd, rises):
    """Integrate -I(Vdd) in A over ps, splitting at 50% root clock crossings."""
    bounds = [time[0], *rises, time[-1]]
    charge = [0.] * (len(bounds)-1)
    for a, b, i, j in zip(time, time[1:], current, current[1:]):
        slot = bisect_right(bounds, a)-1
        while b > bounds[slot+1]:
            edge = bounds[slot+1]
            cut = i + (j-i)*(edge-a)/(b-a)
            charge[slot] -= (edge-a)*(i+cut)/2
            slot += 1
            i, a = cut, edge
        charge[slot] -= (b-a)*(i+j)/2
    return dict(supply_charge_pc=round(sum(charge), 6),
                supply_energy_pj=round(vdd*sum(charge), 6),
                before_first_edge_pj=round(vdd*charge[0], 6),
                root_intervals_pj=[round(vdd*q, 6) for q in charge[1:]])


def shift_readbacks(log):
    # ngspice can flush these two stderr lines midway through a buffered
    # stdout number. Keep the original log for the diagnostic checks.
    notes = "Note: Starting dynamic gmin stepping\nNote: Dynamic gmin stepping completed\n"
    return re.findall(r"(@\S+\[delvto\])\s*=\s*(\S+)", log.replace(notes, ""))


def measure(dest):
    data = json.loads((dest / "schedule.json").read_text())
    trace = dest / "trace.raw"
    time, signals = read_raw(trace, data["stop_ps"])
    vdd = data["supply_v"]
    current = signals.pop("i(vdd)")
    period = data["period_ps"]
    roots = data["rises_ps"]
    clock = {n: edges(time, signals[n], vdd/2)["rise_ps"] for n in
             {"clk", *(ff["CLK"] for ff in data["flops"].values())}}
    if clock["clk"] != roots or any(len(ts) != len(roots) for ts in clock.values()):
        raise ValueError("unexpected number or timing of clock edges")
    latencies = [t-r for pin, ts in clock.items() if pin != "clk" for t, r in zip(ts, roots)]
    if min(latencies) <= 0 or max(latencies) >= .9*period:
        raise ValueError("local clock falls outside the transaction window")

    checks, errors, event_errors = Counter(), [], []
    changes = {}
    for bit in range(40):
        events = edges(time, signals[f"q{bit}"], vdd/2)
        changes[bit] = sorted(events["rise_ps"] + events["fall_ps"])
    records = []
    words = data["words"]
    for k, word in enumerate(words):
        expected = reference("tile", word)
        captured = unknown = 0
        stable = []
        pre = []
        post = []
        for name, ff in data["flops"].items():
            q, d = ff["Q"], ff["D"]
            if re.fullmatch(r"d\d+", d):
                stage, index, want = "launch", k, (word >> int(d[1:])) & 1
            elif re.fullmatch(r"q\d+", q):
                stage, index, want = "result", k+2, (expected >> int(q[1:])) & 1
            elif name.startswith("mid_"):
                stage, index, want = "midpoint", k+1, None
            else:
                raise ValueError(f"unexpected flop {name}")
            edge = clock[ff["CLK"]][index]
            read = roots[index] + .9*period
            dval, before, after = band(time, signals[d], edge, vdd)
            qval, settled, _ = band(time, signals[q], read, vdd)
            if want is None:
                want = dval
            checks[stage] += 1
            if want is None or qval != want or dval != want:
                errors.append(dict(launch=k, flop=name, d=dval, q=qval, want=want))
            if stage == "result":
                bit = int(q[1:])
                if qval is None:
                    unknown |= 1 << bit
                elif qval:
                    captured |= 1 << bit
                if k:
                    transitions = [t for t in changes[bit] if records[-1]["q_read_ps"] < t <= read]
                    toggled = ((records[-1]["expected"] ^ expected) >> bit) & 1
                    if len(transitions) != toggled or any(t <= edge for t in transitions):
                        event_errors.append(dict(launch=k, q=q, clock_ps=edge,
                                                 expected_count=toggled, edges_ps=transitions))
                pre.append(edge-before)
                post.append(after-edge)
                stable.append(settled)
        latest = max(roots[k+2], max(stable))
        records.append(dict(launch=k, expected=expected, actual=None if unknown else captured,
                            q_bad_bits=((captured ^ expected) | unknown).bit_count(),
                            q_unknown_mask=unknown,
                            q_read_ps=roots[k+2]+.9*period,
                            q_settled_after_root_ps=round(latest-roots[k+2], 3),
                            d_pre_ps=round(min(pre), 3), d_post_ps=round(min(post), 3)))
    log = (dest / "run.log").read_text()
    if "row_stress" in data:
        source = (dest / "run.sp").read_text()
        commands = re.findall(r"^alter (\S+) = (\S+)$", source, re.M)
        readings = shift_readbacks(log)
        want = {pin: float(v) for pin, v in commands}
        count = sum(r["nfets"] for r in data["row_stress"])
        if len(want) != count or len(readings) != count or {k: float(v) for k, v in readings} != want:
            raise ValueError("incorrect arithmetic threshold offsets")
    if any(s in log.lower() for s in ("warning", "error", "aborted")):
        raise ValueError(f"ngspice diagnostic at {dest}")
    expected_counts = Counter(launch=384, result=240)
    if data["trial"] == "compact_cut15":
        expected_counts["midpoint"] = 360
    if checks != expected_counts:
        raise ValueError(f"incomplete register checks: {checks}")
    data.pop("flops")
    return dict(**data, clock_latency_ps=[round(min(latencies),3),round(max(latencies),3)],
                samples=len(time), checks=checks, errors=errors, q_event_errors=event_errors,
                results=records, trace_payload_sha256=payload_sha256(trace),
                **energy(time, current, vdd, roots),
                ngspice=re.search(r"(ngspice-\S+) done", log)[1],
                sha256={p.name: hd.digest(p) for p in [trace, dest/"run.sp",dest/"models.spice",dest/"hd.spice"]})
