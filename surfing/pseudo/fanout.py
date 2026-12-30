"""Substitute tap-gated relays in a connected dot product or 2×2 tile."""

import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
sys.path.insert(0, str(SURF.parent))
from surfing.area import estimate
from surfing.optimized import run as optimized
from surfing.tile import run as tile
from surfing.tile.trace import edges, events, read_raw

BUILD = tile.sweep.BUILD / "pseudo"
PERIOD = {"tt": 850, "ff": 600, "ss": 2600}


def circuit(name, relay, corner="tt"):
    """Preserve logical identities in the checker and change only the relay instances."""
    d = optimized.circuit(name, "fanout", corner=corner, period=PERIOD[corner], taper=True)
    if relay == "sbuf":
        return d
    if relay != "psbuf":
        raise ValueError(relay)
    text = d["deck"]
    ident = " vdd sbuf\n"
    if text.count(ident) != sum(n["op"] == "sbuf" for n in d["graph"]["nodes"]):
        raise ValueError("relay count disagrees with graph")
    text = text.replace(ident, " vdd psbuf\n")
    text = text.replace('.include "dual.spice"', '.include "dual.spice"\n.include "relay.spice"')
    return dict(d, deck=text, libs=[*d["libs"], "pseudo/relay.spice"])


def areas():
    """Count all MOS devices and compare both circuits with identical packing assumptions."""
    refs = json.loads((estimate.HERE / "results.json").read_text())["references"]
    rows = {}
    for name in ("dot4", "tile"):
        rows[name] = {}
        for relay in ("sbuf", "psbuf"):
            d = circuit(name, relay)
            graph_hash = optimized.graph_hash(d["graph"])
            # Cross-check every physical subcircuit name against the substituted graph.
            d["graph"]["nodes"] = [dict(n, op=relay) if n["op"] == "sbuf" else n
                                   for n in d["graph"]["nodes"]]
            row = estimate.estimate(name, refs, {}, variant="fanout", candidate=d)
            rows[name][relay] = dict(logic_graph_sha256=graph_hash,
                                     source_sha256=row["source_sha256"],
                                     relay_instances=row["by_group"][relay]["instances"],
                                     mos=row["transistor_count"], width_um=row["gate_width_um"],
                                     folded_um2=row["all_folded_um2"])
    return rows


def overlaps(d, dest):
    """Check every psbuf against its actual data and corresponding timing leaf."""
    t, volts = read_raw(dest / "trace.raw", d["source"]["stop_ps"])
    marks = {k:edges(t, v, d["supply_v"]/2) for k, v in volts.items()}
    windows, phases = [], []
    for n in d["graph"]["nodes"]:
        if n["op"] != "sbuf":
            continue
        i, a = n["id"], n["args"][0]
        fast = marks[f"f{i}"]
        starts = events(tile.rail(a), marks)
        ends = events(tile.rail(i), marks)
        for j, ((at, width, bit), (out, _, seen)) in enumerate(zip(starts, ends, strict=True)):
            rise, fall = fast["rise_ps"][j], fast["fall_ps"][j]
            overlap = min(at+width, fall)-max(at, rise)
            if bit != seen or overlap <= 0 or out <= max(at, rise):
                raise ValueError(f"bad relay {i} at launch {j}")
            windows.append((round(overlap, 3), i, j))
            phases.append(round(out-rise, 3))
    return dict(pulses=len(windows), min_overlap_ps_node_launch=min(windows),
                output_minus_tap_ps=[min(phases), max(phases)])


def summary(report):
    """Require an unfinished arithmetic wave at every subsequent launch."""
    waves = report["overlap"]
    count = len(report["source"]["words"])
    if len(waves) != count-1 or len(report["q"]) != count:
        raise ValueError("incomplete launch sequence")
    for j, wave in enumerate(waves, 1):
        if (wave["new_launch"] != j or wave["before_first_old_output_ps"] <= 0 or
                wave["old_arithmetic_high"] <= 0 or wave["old_arithmetic_pending"] <= 0):
            raise ValueError(f"missing arithmetic overlap at launch {j}")
    def margin(row):
        lo, hi = row["stable_ps"]
        t = row["time_ps"]
        return min(t-lo, hi-t)
    return dict(supply_pj_per_launch=round(report["supply_energy_pj"]/count, 6),
                min_q_margin_ps=round(min(map(margin, report["q"])), 3),
                min_rail_gap_ps=min(row["min_low_gap_ps"] for row in report["levels"]),
                min_lead_ps=min(w["before_first_old_output_ps"] for w in waves),
                min_arithmetic_high=min(w["old_arithmetic_high"] for w in waves),
                min_arithmetic_pending=min(w["old_arithmetic_pending"] for w in waves))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--area", action="store_true", help="only compute the matched area estimates")
    p.add_argument("--control", action="store_true", help="retain the original buffer")
    p.add_argument("--tile", action="store_true", help="simulate four dot products sharing inputs")
    p.add_argument("--corner", choices=PERIOD, default="tt")
    p.add_argument("--remeasure", action="store_true", help="check an existing trace")
    options = p.parse_args()
    BUILD.mkdir(parents=True, exist_ok=True)
    if options.area:
        (BUILD / "areas.json").write_text(json.dumps(areas(), indent=2, sort_keys=True)+"\n")
        return
    relay = "sbuf" if options.control else "psbuf"
    name = "tile" if options.tile else "dot4"
    d = circuit(name, relay, options.corner)
    suffix = "" if options.corner == "tt" else "_"+options.corner
    dest = BUILD / (name+"_"+relay+suffix)
    if not options.remeasure:
        tile.stage_deck(d, dest)
        tile.simulate(dest)
    try:
        report = tile.measure(d, dest)
        if not options.control:
            report["relays"] = overlaps(d, dest)
    except tile.Reject as err:
        (dest / "failure.json").write_text(json.dumps(err.report, indent=2, allow_nan=False)+"\n")
        raise SystemExit(f"FAIL {err}") from err
    report["relay"] = relay
    report["graph_sha256"] = optimized.graph_hash(d["graph"])
    report["summary"] = summary(report)
    (dest / "results.json").write_text(json.dumps(report, indent=2, allow_nan=False)+"\n")
    print("PASS", relay, [q["word"] for q in report["q"]])


if __name__ == "__main__":
    main()
