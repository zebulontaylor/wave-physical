"""Check measured source pulses against the routed tile and bridge."""

import argparse
from bisect import bisect_right
from collections import Counter
from functools import lru_cache
import sys

from measure import measure, save
import source
from source import ARCHIVE, BUILD, CODES, HERE, ROOT, hd

sys.path.insert(0, str(ROOT.parent/"wave-eda"))
from calibration import autotune
from timing import window


@lru_cache(None)
def limits():
    paths = [ARCHIVE / f"{name}.json" for name in ("table", "timing", "summary", "directional")]
    table = autotune.audit(*paths, ROOT/"sensor/results.json", ARCHIVE/"manifest.json")
    expected = {entry["tag"]: entry["clk_code"] for entry in table["entries"]}
    if len(expected) != 3 or expected != CODES:
        raise ValueError("captured requests differ from the audited sensor table")
    timing = autotune.read(paths[1])
    bridge = autotune.read(ROOT/"clock/results.json")["wave_clock_bridge"]
    result = {}
    for c in timing["corners"]:
        tag = c["name"].split("_")[0]
        d = window.solve(dict(timing, corners=[c]), 2, period_ps=1)
        tile = table["scenarios"][tag]
        ctrl = bridge["corners"][c["name"]]["0"]
        if ctrl["pulse_checks"] != 2*bridge["clock_sinks"] or ctrl["hold_slack_ps"] < 0:
            raise ValueError("bridge checks incomplete")
        # 1 ps is an algebraic reference for the signed slacks. The setup
        # bound uses the sum of two actual periods and keeps odd picoseconds.
        s = d["checks"]
        result[tag] = dict(
            setup_fs=(2-s["setup"]["slack_ps"])*1000,
            hold_fs=(1+s["hold"]["slack_ps"])*1000,
            internal_fs=(1-s["internal"]["slack_ps"])*1000,
            directional_fs=tile["directional_min_period_ps"]*1000,
            pulse_fs=tile["pulse_min_period_ps"]*500,
            raw_pulse_fs=ctrl["pulse_floor_ps"]*500,
            raw_period_fs=ctrl["min_period_ps"]*1000)
    return result


def metrics(train):
    if len(train) < 3:
        raise ValueError("need three pulses to check two consecutive periods")
    rise, fall = zip(*train, strict=True)
    if any(type(t) is not int or t <= 0 for t in (*rise, *fall)):
        raise ValueError("crossings must use positive integer fs")
    periods = [b-a for a, b in zip(rise, rise[1:])]
    high = [f-r for r, f in train]
    low = [r-f for f, r in zip(fall, rise[1:])]
    if min(*high, *low) <= 0:
        raise ValueError("crossings out of order")
    duty = [round(100*h/p, 3) for h, p in zip(high, periods)]
    return dict(pulses=len(train), period_fs=[min(periods), max(periods)],
                mean_period_fs=round(sum(periods)/len(periods)),
                high_fs=[min(high), max(high)], low_fs=[min(low), max(low)],
                duty_pct=[min(duty), max(duty)],
                shortest_pair_fs=min(c-a for a, c in zip(rise, rise[2:])))


def screen(burst):
    (start, end), = burst["enable_fs"]
    (opened, closed), = burst["gate_fs"]
    code = burst["code"]
    raw, gated = burst["raw_fs"], burst["gated_fs"]
    bits = dict(q0=code & 1, q1=code >> 1)
    bits.update({f"sel{i}": int(code == i) for i in (1, 2, 3)})
    if (burst["readback"] != bits or
            not 0 < burst["write_close_fs"] < start < opened < closed < end):
        raise ValueError("wrong readback or control order")
    if not code:
        if raw or gated:
            raise ValueError("reserved code generated a pulse")
        return {"parked": True}
    a, b = metrics(raw), metrics(gated)
    rises = [r for r, f in raw]
    first = bisect_right(rises, gated[0][0])-1
    tail = len(raw)-first-len(gated)
    if first < 3 or tail < 1 or raw[0][0] <= start or gated[0][0] <= opened or gated[-1][1] >= end:
        raise ValueError("missing warmup, early gate or missing shutdown")
    delays = []
    for i, (r, f) in enumerate(gated, first):
        x, y = raw[i]
        if not x < r < y < f < raw[i+1][0]:
            raise ValueError("gated clock does not match consecutive raw pulses")
        delays.append(r-x)
    x = limits()[burst["corner"]]
    lo, hi = b["period_fs"]
    slack = dict(setup=b["shortest_pair_fs"]-x["setup_fs"], hold=x["hold_fs"]-hi,
                 internal=lo-x["internal_fs"], directional=lo-x["directional_fs"],
                 high=b["high_fs"][0]-x["pulse_fs"], low=b["low_fs"][0]-x["pulse_fs"],
                 raw_high=a["high_fs"][0]-x["raw_pulse_fs"],
                 raw_low=a["low_fs"][0]-x["raw_pulse_fs"],
                 raw_period=a["period_fs"][0]-x["raw_period_fs"])
    return dict(raw=a, gated=b, warmup_pulses=first, trailing_pulses=tail,
                startup_fs=raw[0][0]-start, last_fall_minus_disable_fs=raw[-1][1]-end,
                rise_latency_fs=[min(delays), max(delays)], slack_fs=slack,
                passed=min(slack.values()) >= 0)


def check_record(row, tag, case):
    spec = source.experiment(tag, case)
    if row["spec"] != spec:
        raise ValueError(f"unexpected {tag} {case} stimulus")
    interval = spec["schedule_ps"]*1000
    bursts = row.get("bursts", [row])
    found = {}
    start = 0
    for b, code in zip(bursts, spec["codes"], strict=True):
        ready = start+10_000_000
        gate = ready+4*interval
        close = gate+spec["cycles"]*interval
        if (b["corner"] != tag or b["code"] != code or
                b["write_close_fs"] != start+6_000_000 or
                b["gate_fs"] != [[gate, close]] or
                b["enable_fs"] != [[ready, close+2*interval]]):
            raise ValueError("request timing or stored code differs from the schedule")
        start = close+4*interval
        if b["raw_fs"] and b["raw_fs"][-1][1] >= start:
            raise ValueError("raw clock still active at the next programming interval")
        found[str(code)] = screen(b)
    if row["stop_fs"] != start + (0 if case == "nominal" else 3000):
        raise ValueError("incomplete simulation")
    if case == "restart":
        periods = [found[str(i)]["gated"]["period_fs"] for i in (1, 2, 3)]
        if any(a[1] >= b[0] for a, b in zip(periods, periods[1:])):
            raise ValueError("preset periods are not ordered")
        if not found[str(CODES[tag])]["passed"]:
            raise ValueError("restart misses nominal timing")
        return found
    result = found[str(CODES[tag])]
    if case in ("nominal", "adjusted") and (not result["passed"] or result["gated"]["pulses"] < 68):
        raise ValueError("nominal burst too short or outside the timing window")
    return result


def inventory(taps, delays=2):
    geometry = autotune.read(ROOT/"surfing/area/hd.json")
    cells = geometry["cells"]
    counts = Counter(row.split()[-1] for row in source.source(taps, delays) if row.startswith("X"))
    sites = sum(cells[name]["sites"]*n for name, n in counts.items())
    fingers = sum(cells[name][k]["fingers"]*n for name, n in counts.items() for k in ("n", "p"))
    area = sites * geometry["width_um"] * geometry["height_um"]
    return dict(delay_cells=delays, taps=list(taps), counts=dict(counts), mos_fingers=fingers, sites=sites,
                cell_area_um2=round(area, 4))


def matrix(adjusted):
    if adjusted:
        for tag in ("tt", "ff", "ss"):
            yield tag, "adjusted"
        return
    for tag in ("tt", "ff", "ss"):
        for case in ("nominal", "restart", "gds", "short"):
            yield tag, case
    for case in ("drop", "raise", "minus", "plus"):
        yield "ss", case


def summarize(path, adjusted=False):
    primary = "adjusted" if adjusted else "nominal"
    diagnostics = {} if adjusted else autotune.read(path/"diagnostics.json")
    if set(diagnostics) != {f"{tag}_{case}" for tag, case in matrix(adjusted) if case != primary}:
        raise ValueError("missing or extra diagnostics")
    results = {}
    for tag, case in matrix(adjusted):
        row = (autotune.read(path/f"{tag}.json") if case == primary
               else diagnostics[f"{tag}_{case}"])
        results.setdefault(tag, {})[case] = check_record(row, tag, case)
    inputs = [HERE/name for name in ("source.py", "measure.py", "screen.py", "loads.py")]
    inputs.extend(ROOT/name for name in (
        "surfing/reference/hd.py", "surfing/tile/shared.py", "surfing/tile/trace.py",
        "surfing/reference/models.sha256", "surfing/models.sha256", "surfing/area/hd.json",
        "clock/results.json", "pvt/cellrc/monitor.spice", "pvt/cellrc/oscillator.spice"))
    inputs += [source.OBSERVED, ARCHIVE/"table.json"]
    hashes = {str(p.relative_to(ROOT.parent)): hd.digest(p) for p in inputs}
    files = ["tt.json", "ff.json", "ss.json"]
    if not adjusted:
        files.append("diagnostics.json")
    hashes.update({name: hd.digest(path/name) for name in files})
    data = dict(limits=limits(), corners=results, sha256=hashes)
    if adjusted:
        return dict(source=inventory(source.ADJUSTED, 1), **data)

    fixed = [code for code in (1, 2, 3)
             if all(cases["restart"][str(code)]["passed"] for cases in results.values())]
    ref = results["ss"]["nominal"]["gated"]["mean_period_fs"]
    sensitivity = {key: round(100*(results["ss"][key]["gated"]["mean_period_fs"]/ref-1), 3)
                   for key in ("drop", "raise", "minus", "plus")}
    return dict(source=inventory(source.TAPS), shorter_source=inventory(source.SHORT),
                common_codes=fixed, ss_period_change_pct=sensitivity, **data)


def collect(dest, adjusted=False):
    dest.mkdir(exist_ok=True, parents=True)
    diagnostics = {}
    for tag, case in matrix(adjusted):
        row = measure(tag, case)
        check_record(row, tag, case)
        if case in ("nominal", "adjusted"):
            save(dest/f"{tag}.json", row)
        else:
            diagnostics[f"{tag}_{case}"] = row
    if diagnostics:
        save(dest/"diagnostics.json", diagnostics)
    save(dest/"results.json", summarize(dest, adjusted))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--collect", action="store_true", help="rebuild from raw ngspice traces")
    action.add_argument("--run", action="store_true", help="simulate all cases before collection")
    parser.add_argument("--adjusted", action="store_true", help="check the one-delay GDS source")
    args = parser.parse_args()
    subdir = "adjusted" if args.adjusted else "."
    dest = HERE/subdir
    if args.run:
        for tag, case in matrix(args.adjusted):
            source.simulate(tag, case)
    if args.collect or args.run:
        dest = BUILD/"archive"/subdir
        collect(dest, args.adjusted)
    result = summarize(dest, args.adjusted)
    if result != autotune.read(dest/"results.json"):
        raise ValueError("changed measurements or inputs")
    for tag, cases in result["corners"].items():
        g = cases["adjusted" if args.adjusted else "nominal"]["gated"]
        lo, hi = g["period_fs"]
        print(f"{tag.upper()} code {CODES[tag]}, {g['pulses']} pulses, {lo/1000:.3f}–{hi/1000:.3f} ps")
    print(dest/"results.json")


if __name__ == "__main__":
    main()
