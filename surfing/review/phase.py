"""Perturb the transmitters feeding bit zero, with and without local assistance."""

import argparse
from bisect import bisect_left
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.tile import run
from surfing.tile.measure import check_pair, expected
from surfing.tile.trace import edges, events, read_raw


BUILD = run.BUILD.parent / "review"
EXTRA_FF = 20
CASES = ("on", "on_loaded", "off", "off_loaded")


def cone(graph, output=0):
    """Follow every fan-in of output bit zero, stopping at the transmitter bank."""
    nodes = {n["id"]: n for n in graph["nodes"]}
    levels = [[graph["outputs"][output]]]
    for depth in range(graph["depth"], 0, -1):
        if any(nodes[i]["level"] != depth for i in levels[-1]):
            raise ValueError("unbalanced logic in the bit-zero path")
        levels.append(sorted({pin for i in levels[-1] for pin in nodes[i]["args"]}))
    if len(levels[-1]) != 8 or set(levels[-1]) - set(graph["inputs"]):
        raise ValueError("expected the low bits of four operand pairs")
    count = sum(len(level) == 1 for level in levels)
    if (not count or any(len(level) != 1 for level in levels[:count])
            or nodes[levels[count-1][0]]["op"] != "sxor"
            or any(nodes[level[0]]["op"] != "sbuf" for level in levels[:count-1])):
        raise ValueError("expected one final XOR followed by relays")
    return levels[::-1]


def paired_words():
    """Give all four dots the same inputs so their bit-zero paths are comparable."""
    return [((word & 0xffff) | (word >> 16) << 32) * 0x10001
            for word in run.analog("dot4")[:4]]


def controls(name):
    return ("on", "on_loaded", "off_loaded") if name == "tile" else CASES


def symmetric_tile(design):
    """Only the static operand sequence and burst duration may differ."""
    if not design["by_output"]:
        raise ValueError("paired dots require one timing tree per output")
    options = {k: design[k] for k in ("corner", "assist", "by_output", "wn", "energy", "sized")}
    options.update(period=design["source"]["period_ps"], step=design["step_ps"])
    options["spine_builder"] = run.tapered if design["tapered"] else run.spine
    control = run.design("tile", words=design["source"]["words"], **options)
    if control["deck"] != design["deck"]:
        raise ValueError("tile controls differ from the selected hardware")
    return run.design("tile", words=paired_words(), **options)


def experiment(name, rev, corner, case):
    if case not in controls(name):
        raise ValueError(f"unknown control {case}")
    design = run.variant(name, rev, corner=corner, assist=case.startswith("on"))
    if case.endswith("_loaded"):
        if name == "tile":
            design = symmetric_tile(design)
        # Change both rail loads. No auxiliary signal drives a data or timing pin.
        for tx in cone(run.graph.build(name))[0]:
            for rail in run.rail(tx):
                card = f"Cwire{rail} {rail} 0 1f\n"
                if design["deck"].count(card) != 1:
                    raise ValueError(f"missing unit wire capacitance on {rail}")
                loaded = f"Cwire{rail} {rail} 0 {1 + EXTRA_FF}f\n"
                design["deck"] = design["deck"].replace(card, loaded)
    return design


def simulate(name, rev, corner, case, folder):
    design = experiment(name, rev, corner, case)
    if folder.exists():
        # Resume a series only if the existing simulation finished successfully.
        if not (folder / "trace.raw").is_file():
            raise FileExistsError(f"unfinished simulation at {folder}")
        inspect(design, folder, probes(paths(name), case))
        print("Reusing matching completed trace", flush=True)
        return
    folder.mkdir(parents=True)
    run.stage_deck(design, folder)
    run.simulate(folder)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def check_includes(folder, design):
    """Compare the staged netlists to the same public models and cell definitions."""
    run.sweep.fetch_models()
    with TemporaryDirectory(dir=folder.parent) as tmp:
        run.stage(Path(tmp), design["corner"])
        files = [Path(tmp) / name for name in ("and.spice", "models.spice")]
        files.extend(run.SURF / path for path in design["libs"])
        hashes = {p.name: digest(p) for p in files}
    included = set(re.findall(r'^\.include "([^"]+)"$', design["deck"], re.M))
    if included != set(hashes) or {p: digest(folder / p) for p in included} != hashes:
        raise ValueError(f"changed models or cells in {folder}")
    return hashes


def stored_edges(checks, time, signals, selected=None):
    """Require the same number of receiver transitions at 10%, 50% and 90%."""
    stored = {}
    for pin in selected or checks["pins"]["q"]:
        mid = checks["edges"][pin]
        for factor in (.1, .9):
            crossings = edges(time, signals[pin], checks["supply_v"]*factor)
            if any(len(crossings[k]) != len(mid[k]) for k in ("rise_ps", "fall_ps")):
                raise ValueError(f"{pin} has extra or incomplete transitions at {factor} VDD")
        stored[pin] = {k: mid[k] for k in ("rise_ps", "fall_ps")}
    return stored


def failed_control(design, failure, time, signals, pins):
    """Retain a failed control, provided its preselected path remains valid."""
    vdd, source = design["supply_v"], design["source"]
    truth = [expected(design["graph"], w) for w in source["words"]]
    runts, wrong = [], {}
    for i in range(len(truth[0])):
        pair = run.rail(i)
        trace = {pin: edges(time, signals[pin], vdd/2) for pin in pair}
        observed = [bit for _, _, bit in events(pair, trace)]
        if observed != [bits[i] for bits in truth]:
            wrong[str(i)] = observed
        for pin in pair:
            event = trace[pin]
            for start, peak in zip(event["rise_ps"], event["peak_v"], strict=True):
                if peak < .9*vdd:
                    runts.append([pin, start, peak])
    if any(int(row[0][1:]) in pins for row in runts) or pins.intersection(map(int, wrong)):
        raise ValueError("the selected control path lost a full-swing pulse")

    # Even when a rail disappears, the receiver can retain a clean but wrong bit.
    readings = []
    for j in range(len(truth)):
        stamp = source["rise_ps"] + (j+2)*source["period_ps"]
        k = bisect_left(time, stamp)
        lower, upper = 0, time[-1]
        word = 0
        unsettled = {}
        for i, pin in enumerate(design["pins"]["q"]):
            volts = signals[pin]
            high = volts[k] > vdd/2
            left, right = k-1, k
            while left >= 0 and (volts[left] >= .9*vdd if high else volts[left] <= .1*vdd):
                left -= 1
            while right < len(time) and (volts[right] >= .9*vdd if high else volts[right] <= .1*vdd):
                right += 1
            if left == k-1 or right == k:
                if design["name"] != "tile" or i in (0, 30):
                    raise ValueError(f"{pin} unsettled at {stamp} ps")
                unsettled[pin] = [round(v*1e6) for v in volts[k-1:k+1]]
                continue
            if high:
                word |= 1 << i
            if design["name"] != "tile" or i in (0, 30):
                lower, upper = max(lower, time[left+1]), min(upper, time[right-1])
        reading = dict(time_ps=stamp, word=word, stable_ps=[round(lower, 3), round(upper, 3)])
        if unsettled:
            reading.update(word=None, settled_high=word, unsettled_uv=unsettled)
        readings.append(reading)
    return readings, dict(first=failure, runts=runts, wrong_rails=wrong)


def inspect(design, folder, pins):
    """Read each absolute rise time and its local fast arrival, rounded to fs."""
    hashes = check_includes(folder, design)
    log = (folder / "run.log").read_text().lower()
    if any(word in log for word in ("warning", "aborted", "error")):
        raise ValueError(f"check {folder / 'run.log'}")
    failure = None
    selected = None
    try:
        checks = run.measure(design, folder)
    except run.Reject as err:
        if design["assist"] or err.failure["kind"] not in ("pulse", "rail"):
            raise
        checks = err.report
    time, signals = read_raw(folder / "trace.raw", design["source"]["stop_ps"])
    if "failure" in checks:
        checks["q"], failure = failed_control(design, checks["failure"], time, signals, pins)
        if design["name"] == "tile":
            selected = ("q0", "q30")
    vdd = design["supply_v"]
    rows = {}
    for i in sorted(pins):
        pair = run.rail(i)
        trace = {key: edges(time, signals[key], vdd/2) for key in pair}
        data = events(pair, trace)
        check_pair(pair, data, signals, time, vdd)
        fast = signals[f"f{i}"]
        strobe_trace = edges(time, fast, vdd/2)
        leaf = strobe_trace["rise_ps"]
        if (len(leaf) != len(strobe_trace["fall_ps"]) or min(strobe_trace["peak_v"]) < .9*vdd
                or any(max(signals[key][0], signals[key][-1]) > .1*vdd
                       for key in (*pair, f"f{i}"))):
            raise ValueError(f"invalid pulse or timing signal on path node {i}")
        values = []
        for (rise, width, bit), strobe in zip(data, leaf, strict=True):
            k = bisect_left(time, rise)
            fraction = (rise - time[k-1]) / (time[k] - time[k-1])
            voltage = fast[k-1] + fraction * (fast[k] - fast[k-1])
            values.append([round(1000 * rise), round(1000 * strobe), round(voltage/vdd, 5),
                           round(1000 * width), bit])
        rows[str(i)] = values
    return dict(deck_sha256=checks["deck_sha256"], samples_sha256=checks["samples_sha256"],
                includes_sha256=hashes, ngspice=checks["ngspice"], samples=checks["samples"],
                failure=failure, q=checks["q"], q_edges=stored_edges(checks, time, signals, selected),
                rows=rows)


def paths(name):
    graph = run.graph.build(name)
    return [cone(graph, i) for i in range(0, len(graph["outputs"]), 10)]


def probes(routes, case="on"):
    if case == "off_loaded" and len(routes) == 4:
        routes = (routes[0], routes[3])
    return {i for route in routes for level in route for i in level}


def diff(a, b):
    """Change in absolute data delay, local timing delay and relative phase in fs."""
    data = b[0] - a[0]
    fast = b[1] - a[1]
    return data, fast, data - fast


def shifts(nominal, loaded, route):
    """Preserve signed per-word changes at the last XOR and the final relay."""
    stages = []
    for level in route:
        points = [diff(a, b) for i in level for a, b in
                  zip(nominal[str(i)], loaded[str(i)], strict=True)]
        stages.append([[min(v), max(v)] for v in zip(*points)])
    arithmetic = next(level[0] for level in route if len(level) == 1)
    last = route[-1][0]

    def movement(pin):
        return [diff(a, b)[0] for a, b in zip(nominal[str(pin)], loaded[str(pin)], strict=True)]

    return dict(stages_fs=stages, xor_fs=movement(arithmetic), result_fs=movement(last))


def receiver_shift(reference, delayed):
    return {edge.removesuffix("_ps"): [round((b-a)*1000) for a, b in
                                       zip(reference[edge], delayed[edge], strict=True)]
            for edge in ("rise_ps", "fall_ps")}


def paired(cases, routes):
    """Compare simultaneous arrivals in three dots against untouched dot [1,1]."""
    nodes = {n["id"]: n for n in run.graph.build("tile")["nodes"]}
    control = routes[3]
    shifted = cases["on_loaded"]["rows"]
    baseline = {p: rows[:2] for p, rows in cases["on"]["rows"].items()}
    first_two = {p: rows[:2] for p, rows in shifted.items()}
    result = dict(simultaneous=[], nominal_pair=[], first_two_same_dot=[])
    for i, route in enumerate(routes[:3]):
        match = {x: y for stage, ref in zip(route, control, strict=True)
                 for x, y in zip(stage, ref, strict=True)}
        for x, y in match.items():
            if x in nodes and (nodes[x]["op"] != nodes[y]["op"] or
                               [match[p] for p in nodes[x]["args"]] != nodes[y]["args"]):
                raise ValueError("different circuits in paired quadrants")
        for mode, label in (("on_loaded", "simultaneous"), ("off_loaded", "off_simultaneous")):
            if mode == "off_loaded" and i != 0:
                continue
            rows = cases[mode]["rows"]
            for x, y in match.items():
                if [r[4] for r in rows[str(x)]] != [r[4] for r in rows[str(y)]]:
                    raise ValueError("different input activity in paired quadrants")
            ref = {str(x): rows[str(y)] for x, y in match.items()}
            change = shifts(ref, rows, route)
            q = cases[mode]["q_edges"]
            change["stored_fs"] = receiver_shift(q["q30"], q[f"q{10*i}"])
            result.setdefault(label, []).append(change)
        nominal = {str(x): baseline[str(y)] for x, y in match.items()}
        result["nominal_pair"].append(shifts(nominal, baseline, route))
    for route in routes:
        result["first_two_same_dot"].append(shifts(baseline, first_two, route))
    return result


def summarize(cases, routes):
    if len(routes) == 4:
        return paired(cases, routes)
    result = {}
    for mode in ("on", "off"):
        baseline = cases[mode]["rows"]
        perturbed = cases[mode + "_loaded"]["rows"]
        path = shifts(baseline, perturbed, routes[0])
        path["stored_fs"] = receiver_shift(cases[mode]["q_edges"]["q0"],
                                           cases[mode+"_loaded"]["q_edges"]["q0"])
        result[mode] = dict(paths=[path])
    return result


def check_rows(design, rows):
    """Check rail polarity, reset gaps and causal order along the whole path."""
    source = design["source"]
    truth = [expected(design["graph"], w) for w in source["words"]]
    nodes = {str(n["id"]): n for n in design["graph"]["nodes"]}
    for pin, points in rows.items():
        gap_start, previous = 0, 0
        for j, (row, word) in enumerate(zip(points, truth, strict=True)):
            data, fast, fraction, width, bit = row
            root = 1000*(source["rise_ps"] + j*source["period_ps"])
            if not (max(root, gap_start) < data < data+width < 1000*source["stop_ps"]
                    and max(root, previous) < fast < 1000*source["stop_ps"]
                    and abs(data-fast) < 500*source["period_ps"]
                    and isfinite(fraction) and bit == word[int(pin)]):
                raise ValueError(f"invalid event at node {pin}, launch {j}")
            gap_start, previous = data+width, fast
            if pin in nodes:
                args = [rows[str(i)][j] for i in nodes[pin]["args"]]
                ready = max(arg[0] for arg in args)
                released = min(arg[0]+arg[3] for arg in args)
                if not (ready < released and 0 < data-ready < 1000*source["period_ps"]):
                    raise ValueError(f"inconsistent inputs to node {pin}, launch {j}")


def check_storage(design, evidence):
    source = design["source"]
    selected = design["pins"]["q"]
    if evidence["failure"] and design["name"] == "tile":
        selected = ("q0", "q30")
    mask = sum(1 << int(p[1:]) for p in selected if int(p[1:]) % 10 == 0)
    for j, (word, q) in enumerate(zip(source["words"], evidence["q"], strict=True)):
        read = source["rise_ps"] + (j+2) * source["period_ps"]
        lo, hi = q["stable_ps"]
        unsettled = q.get("unsettled_uv", {})
        if (bool(unsettled) != (q["word"] is None) or bool(unsettled) != ("settled_high" in q)
                or set(unsettled).intersection(selected)):
            raise ValueError(f"unsettled selected bit for launch {j}")
        mismatch = q.get("settled_high", q["word"]) ^ run.graph.reference(design["name"], word)
        if (not (lo <= read <= hi and q["time_ps"] == read)
                or mismatch & mask or (mismatch and not evidence["failure"])):
            raise ValueError(f"incorrect stored result for launch {j}")
    if set(evidence["q_edges"]) != set(selected):
        raise ValueError("missing receiver")
    for pin in selected:
        i = int(pin[1:])
        previous = 0
        want = {"rise_ps": [], "fall_ps": []}
        for j, q in enumerate(evidence["q"]):
            bit = (q.get("settled_high", q["word"]) >> i) & 1
            if previous != bit:
                want["rise_ps" if bit else "fall_ps"].append(j)
            previous = bit
        for edge, launches in want.items():
            for j, at in zip(launches, evidence["q_edges"][pin][edge], strict=True):
                earliest = evidence["q"][j-1]["time_ps"] if j else 0
                output = str(design["graph"]["outputs"][i])
                if output in evidence["rows"]:
                    earliest = max(earliest, evidence["rows"][output][j][0]/1000)
                if not earliest < at < evidence["q"][j]["time_ps"]:
                    raise ValueError(f"bad receiver transition on {pin} for launch {j}")


def check(report):
    """Rebuild each deck and reconstruct both comparisons from the measured events."""
    name, rev, corner = (report[k] for k in ("name", "revision", "corner"))
    cases = report["cases"]
    routes = paths(name)
    selected = controls(name)
    if (report["extra_ff"] != EXTRA_FF or report["paths"] != routes or set(cases) != set(selected)
            or report["model_revision"] != run.sweep.REV):
        raise ValueError("changed stimulus or missing control")
    if name == "tile" and report["reference_source"]["words"][:2] != report["source"]["words"][:2]:
        raise ValueError("tile control does not share the two reference launches")
    for case, evidence in cases.items():
        pins = {str(i) for i in probes(routes, case)}
        design = experiment(name, rev, corner, case)
        key = "reference_source" if name == "tile" and case == "on" else "source"
        if (design["source"] != report[key]
                or sha256(design["deck"].encode()).hexdigest() != evidence["deck_sha256"]):
            raise ValueError(f"{case}: simulation deck changed")
        if evidence["includes_sha256"] != cases["on"]["includes_sha256"]:
            raise ValueError(f"{case}: different devices or cells")
        for p in design["libs"]:
            if evidence["includes_sha256"][Path(p).name] != digest(run.SURF / p):
                raise ValueError(f"{p} changed after simulation")
        if not re.fullmatch(r"[0-9a-f]{64}", evidence["samples_sha256"]):
            raise ValueError(f"{case}: missing sample hash")
        if set(evidence["rows"]) != pins:
            raise ValueError(f"{case}: incomplete path events")
        failure = evidence["failure"]
        if failure:
            bad = set(failure["wrong_rails"]) | {r[0][1:] for r in failure["runts"]}
            if design["assist"] or not bad or pins.intersection(bad):
                raise ValueError(f"{case}: failed pulse invalidates the comparison")
        check_rows(design, evidence["rows"])
        check_storage(design, evidence)
    if report["summary"] != summarize(cases, routes):
        raise ValueError("summary differs from recorded events")


def collect(name, rev, corner, base, reference=None):
    routes = paths(name)
    cases = {}
    for case in controls(name):
        folder = reference if case == "on" and reference else base / case
        design = experiment(name, rev, corner, case)
        cases[case] = inspect(design, folder, probes(routes, case))
    report = dict(name=name, revision=rev, corner=corner, source=design["source"],
                  model_revision=run.sweep.REV,
                  paths=routes, extra_ff=EXTRA_FF, cases=cases,
                  summary=summarize(cases, routes))
    if name == "tile":
        report["reference_source"] = experiment(name, rev, corner, "on")["source"]
    check(report)
    return report


def show(report):
    for case, evidence in report["cases"].items():
        if evidence["failure"]:
            print(case, "FAIL outside the compared paths, stored",
                  json.dumps([q["word"] for q in evidence["q"]]))
    if report["name"] == "tile":
        for key in ("simultaneous", "off_simultaneous"):
            if key in report["summary"]:
                path = report["summary"][key][0]
                print(key, "tile [0,0] minus [1,1] (fs)", "TX range", path["stages_fs"][0][0],
                      "XOR", path["xor_fs"], "output", path["result_fs"])
        return
    print(report["name"], report["revision"], report["corner"], "loaded minus baseline (fs)")
    for mode in ("on", "off"):
        values = report["summary"][mode]
        path = values["paths"][0]
        print(mode, "TX range", path["stages_fs"][0][0], "XOR", path["xor_fs"],
              "output", path["result_fs"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=("dot4", "tile"))
    parser.add_argument("revision")
    parser.add_argument("--corner", choices=run.CORNERS, default="tt")
    parser.add_argument("--simulate", nargs="+", choices=CASES)
    parser.add_argument("--collect", action="store_true", help="read all required transient traces")
    parser.add_argument("--reference", type=Path, help="reuse this unmodified assisted run")
    parser.add_argument("--check", type=Path, help="verify saved event data without ngspice")
    args = parser.parse_args()
    base = BUILD / args.revision / args.name / args.corner
    if args.check:
        if args.simulate or args.collect or args.reference:
            parser.error("--check reads a saved report only")
        report = json.loads(args.check.read_text())
        if (report["name"], report["revision"], report["corner"]) != (args.name, args.revision, args.corner):
            parser.error("report describes a different experiment")
        check(report)
        show(report)
        return
    if not (args.simulate or args.collect) or (args.reference and not args.collect):
        parser.error("use --simulate, --collect [--reference PATH] or --check PATH")
    for case in args.simulate or ():
        print(f"Simulating {base / case}", flush=True)
        simulate(args.name, args.revision, args.corner, case, base / case)
    if args.collect:
        report = collect(args.name, args.revision, args.corner, base, args.reference)
        (base / "phase.json").write_text(json.dumps(report, allow_nan=False, indent=2) + "\n")
        show(report)


if __name__ == "__main__":
    main()
