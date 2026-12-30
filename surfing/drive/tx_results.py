"""Check both polarities at every driver and receiving pin up to the first ANDs."""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re

from surfing.drive.tx import select
from surfing.extracted.check import issue, tx_holds
from surfing.tile.measure import check_pair, span
from surfing.tile.trace import edges, events, payload_sha256, read_raw

HERE = Path(__file__).resolve().parent


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def quality(pairs, traces, signals, time, vdd, launches):
    """Each buffer and first-level AND must send zero then one, once each."""
    faults = {}
    peaks = {}
    inactive = []
    gaps = []
    for pair in pairs:
        for pin in pair:
            peaks[pin] = round(max(signals[pin]), 5)
        try:
            pulses = events(pair, traces)
            if [p[2] for p in pulses] != [0, 1]:
                raise ValueError("expected zero then one")
            if not launches[0] < pulses[0][0] < launches[1] < pulses[1][0]:
                raise ValueError("event outside launch window")
            if max(signals[k][-1] for k in pair) >= .1*vdd:
                raise ValueError("no final reset")
            quiet, gap = check_pair(pair, pulses, signals, time, vdd)
            inactive.append(quiet)
            gaps.append(gap)
            if any(max(signals[k]) < .9*vdd for k in pair):
                raise ValueError("weak rail")
        except ValueError as error:
            faults[pair[0]] = str(error)
    weakest = min(peaks, key=peaks.get)
    return dict(pairs=len(pairs), failing_pairs=faults,
                weak_v={k: v for k, v in peaks.items() if v < .9*vdd},
                weakest=weakest, min_peak_v=peaks[weakest],
                max_inactive_v=round(max(inactive), 5) if inactive else None,
                min_gap_ps=round(min(gaps), 3) if gaps else None)


def timing(ids, traces, signals, time, vdd, launches):
    """Report strobe and pulse timing at each stage on the two complementary words."""
    levels = []
    for start, end in ((0, 64), (64, 192), (192, 448), (448, 704)):
        stage = [i for i in ids if start <= i < end]
        fast, data, phases, faults = [], [], [], {}
        for i in stage:
            leaf = f"f{i}"
            strobe = traces[leaf]
            error = issue([leaf], signals, traces, vdd)
            if error or len(strobe["rise_ps"]) != 2:
                faults[leaf] = error or "count"
                continue
            if start == 0:
                port = f"pin_xtx{i}_d"
                if tx_holds(time, signals[port], strobe, [0, 1], vdd) is not None:
                    faults[port] = "hold"
            for j, (rail, suffix) in enumerate((("n", "f"), ("t", "t"))):
                edge = strobe["rise_ps"][j]
                fast.append(edge-launches[j])
                rises = traces[rail+str(i)]["rise_ps"]
                if len(rises) == 1:
                    data.append(rises[0]-launches[j])
                    if abs(rises[0]-edge) > (launches[1]-launches[0])/2:
                        faults[rail+str(i)] = "phase"
                if start:
                    args = [traces[f"pin_xg{i}_{arg}{suffix}"]["rise_ps"]
                            for arg in ("ab" if start == 448 else "a")]
                    if all(len(t) == 1 for t in args):
                        phases.append(max(t[0] for t in args)-edge)
        levels.append(dict(level=len(levels), gates=len(stage), faults=faults,
                           fast_after_launch_ps=span(fast) if fast else None,
                           output_edges=len(data), output_after_launch_ps=span(data) if data else None,
                           last_input_minus_fast_ps=span(phases) if phases else None))
    return levels


def collect(folder, plan):
    info = json.loads((folder / "results.json").read_text())
    data = folder / "trace.raw"
    if digest(folder / "run.sp") != info["deck_sha256"] or payload_sha256(data) != info["samples_sha256"]:
        raise ValueError(f"stale waveform or deck in {folder}")
    for file, expected in info["includes_sha256"].items():
        if digest(folder / file) != expected:
            raise ValueError(f"changed cell library {file}")
    if any(info["annotation"][key] != plan[key] for key in ("graph_sha256", "spef_sha256")):
        raise ValueError("route differs from transmitter plan")
    source = info["source"]
    if source["words"] != [0, 2**64-1]:
        raise ValueError("expected complementary all-zero and all-one launch")
    vdd = info["supply_v"]
    time, signals = read_raw(data, source["stop_ps"])
    traces = {k: edges(time, v, vdd/2) for k, v in signals.items()}
    launches = traces["clk"]["rise_ps"]
    if launches != [source["rise_ps"], source["rise_ps"] + source["period_ps"]]:
        raise ValueError("incorrect launches")
    drivers = [(k, "n"+k[1:]) for k in traces if re.fullmatch(r"t\d+", k)]
    sinks = [(k, k[:-1]+"f") for k in traces if re.fullmatch(r"pin_xg\d+_[ab]t", k)]
    ids = sorted(int(k[1:]) for k, _ in drivers)
    targets = sorted(int(k[1:]) for k in info["outputs"] if k.startswith("t"))
    if (not all(448 <= i <= 703 for i in targets) or [i for i in ids if i >= 448] != targets
            or len(sinks) != sum(i >= 64 for i in ids) + len(targets)):
        raise ValueError("expected single-pair tile launch, buffer tree and first ANDs")
    result = {k: info[k] for k in ("active_cells", "load_cells", "annotation", "corner",
                                   "temperature_c", "ngspice", "step_ps", "source", "supply_v",
                                   "deck_sha256", "samples_sha256", "includes_sha256")}
    result["levels"] = timing(ids, traces, signals, time, vdd, launches)
    for key, pairs in (("drivers", drivers), ("sinks", sinks)):
        result[key] = quality(pairs, traces, signals, time, vdd, launches)
    peaks = {k: round(max(signals[k]), 5) for pair in drivers for k in pair}
    if peaks != info["peak_v"]:
        raise ValueError("saved driver peaks differ from samples")
    result["tx_peak_v"] = {k: peaks[k] for k in sorted(peaks) if int(k[1:]) in (48, 49, 59)}
    outputs = info["outputs"]
    for k, row in outputs.items():
        if row["max_v"] != peaks[k]:
            raise ValueError(f"stale AND peak at {k}")
    overlaps = {k: v["overlap_ps"] for k, v in outputs.items() if v["overlap_ps"] is not None}
    result["and_count"] = len(targets)
    result["missing_overlap"] = sorted(set(outputs) - overlaps.keys())
    result["min_overlap_ps"] = min(overlaps.values(), default=None)
    report_ids = {512, 513, 547, 640, 652, 653}
    report_ids.update(int(k[1:]) for k, v in outputs.items() if v["max_v"] < .9*vdd)
    result["and_rails"] = {k: [v["overlap_ps"], v["max_v"]] for k, v in outputs.items()
                           if int(k[1:]) in report_ids}
    return result


def report(root, prefix=False, route=None):
    plan = select(route) if route else json.loads((HERE / "tx_plan.json").read_text())
    control = (root / "tx_control/run.sp").read_text()
    changed = (root / "tx_double/run.sp").read_text()
    if changed.replace('.include "tx.spice"\n', '').replace(" drive_tx\n", " surf_tx\n") != control:
        raise ValueError("control changed beyond transmitter substitution")
    names = ["tx_control", "tx_double", "tx_extended"]
    if prefix:
        names.append("tx_prefix")
    rows = {name: collect(root / name, plan) for name in names}
    for key, value in rows["tx_control"]["includes_sha256"].items():
        if value != rows["tx_double"]["includes_sha256"][key]:
            raise ValueError(f"control library differs at {key}")
    if prefix and rows["tx_prefix"]["and_count"] != 256:
        raise ValueError("incomplete first AND stage")
    return dict(rail_fields=["overlap_ps", "max_v"], cases=rows)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--prefix", action="store_true")
    parser.add_argument("--route", type=Path, help="verify against a rebuilt route")
    args = parser.parse_args()
    print(json.dumps(report(args.root, args.prefix, args.route), indent=2, allow_nan=False))
