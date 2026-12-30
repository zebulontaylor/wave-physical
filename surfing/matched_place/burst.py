"""Measure every logic sink against its own assist on coupled dot simulations."""

from argparse import ArgumentParser
from collections import defaultdict
import json
from pathlib import Path
from statistics import median

from surfing.compact_rc.measure import extrema
from surfing.tile.trace import edges, events, payload_sha256, read_raw
from surfing.wires.report import digest, distribution
from .profile import BASE, BURST, HERE
from .routed import MATCHED


def signals(folder, report):
    raw = folder/"trace.raw"
    if report["samples_sha256"] != payload_sha256(raw):
        raise ValueError("unexpected SPICE signal payload")
    time, values = read_raw(raw, report["source"]["stop_ps"])
    tr = {k: edges(time, v, .5*report["supply_v"]) for k, v in values.items()}
    reference = json.loads((HERE/"reference.json").read_text())
    count = len(report["source"]["words"])
    source = json.loads((BASE/"graph.json").read_text())
    arcs, clocks = defaultdict(dict), defaultdict(dict)
    incomplete = []
    for pin in reference["residual_ps"]:
        name, port = pin.split(":")
        fast = "f"+name[2:]
        level = source["cells"][name][1]["fast"].split("_")[1]
        pair = [f"pin_{name}_{port[0]}{rail}" for rail in ("t", "f")]
        try:
            data = events(pair, tr)
        except ValueError:
            incomplete.append(pin)
            continue
        rises = tr[fast]["rise_ps"]
        if len(data) != count or len(rises) != count:
            incomplete.append(pin)
            continue
        clocks[level][fast] = rises
        arcs[level][pin] = median(x[0]-t for x, t in zip(data, rises, strict=True))
    skew, centers = {}, {}
    errors, spread = [], []
    for level, row in arcs.items():
        centers[level] = round(median(row.values()), 3)
        errors.extend(round(abs(t-reference["center_ps"][level]), 3) for t in row.values())
        spread.extend(round(abs(t-centers[level]), 3) for t in row.values())
        skew[level] = round(max(max(ts)-min(ts) for ts in zip(*clocks[level].values(),
                                                                strict=True)), 3)
    selected = {k: v for k, v in tr.items()
                if k in {"pin_xg217_ct", "pin_xg217_cf", "pin_xg218_ct", "pin_xg218_cf"}}
    return dict(max_assist_skew_ps=skew, center_ps=centers, incomplete_sinks=incomplete,
                abs_ref_residual_ps=distribution(errors), abs_recentered_ps=distribution(spread),
                f159_min_v=min(tr["f159"]["peak_v"], default=None),
                pair187_sinks=extrema(time, values, selected),
                pair149=extrema(time, values, {k: tr[k] for k in ("t149", "n149")}),
                pair190=extrema(time, values, {k: tr[k] for k in ("t190", "n190")}))


def result(folder, period, design):
    j = json.loads((folder/"results.json").read_text())
    if (j["source"]["period_ps"] != period or j["data_offset_ps"] != 70
            or not j["annotation"]["coupled"] or j["corner"] != "tt"
            or j["annotation"]["spef_sha256"] != digest(design/"routed.spef")
            or j["annotation"]["graph_sha256"] != digest(design/"graph.json")):
        raise ValueError("wrong trial, stimulus or extraction")
    return j


def compare(period, control, trial):
    a, b = result(control, period, BASE), result(trial, period, MATCHED)
    for key in ("source", "step_ps", "temperature_c", "supply_v", "includes_sha256", "coverage",
                "ramp_ps", "ngspice"):
        if a[key] != b[key]:
            raise ValueError(f"different {key}")
    for key in ("ideal_deck_sha256", "ladder", "instances", "cell_area_um2", "generated_masters"):
        if a["annotation"][key] != b["annotation"][key]:
            raise ValueError(f"different {key}")
    stats = {}
    for label, folder, row in (("tight", control, a), ("matched", trial, b)):
        keep = ("verdict", "samples_sha256", "errors", "common_q_bands_ps", "guarded_read_ps",
                "data_extrema", "energy_per_launch_pj")
        stats[label] = {k: row[k] for k in keep}
        stats[label].update(signals(folder, row), assists=row["quality"]["timing"],
                            logic_inputs=row["quality"]["logic_inputs"])
    return stats


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("period", type=int, choices=(560, 600, 640))
    parser.add_argument("trial", type=Path)
    parser.add_argument("--control", type=Path, default=BURST)
    args = parser.parse_args()
    print(json.dumps(compare(args.period, args.control, args.trial), sort_keys=True, indent=2))
