"""Run one four-product dot or four local dots sharing their inputs and clock."""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from surfing.compact_rc.deck import BUILD, GENERATED, HERE, ROUTE, digest, tune
from surfing.compact_rc.measure import extrema
from surfing.compact_wire.measure import report, window
from surfing.compact_wire.run import prepare
from surfing.extracted.run import simulate, stage
from surfing.tile.trace import edges, events, read_raw, widths
from surfing.tile.measure import expected


def dot_design(route, period, offset, ladder, clk2=None, nominal=False, coupled=False,
               count=6, corner="tt", step=None):
    profile = json.loads((route/"graph.json").read_text())["profile"]
    if profile not in ("inset", *GENERATED):
        raise ValueError("expected inset or generated logic cells")
    d = prepare(route, profile, count, period, offset, coupled=coupled, nominal=nominal, corner=corner)
    copies = 4 if "tx_bits" in d else 1
    if (d["name"] != ("tile" if copies == 4 else "dot4") or len(d["groups"]) != 32*copies or
            any(len(tx) != 2 for tx in d["groups"]) or len(d["pins"]["q"]) != 10*copies):
        raise ValueError("expected 32 two-pair launchers and ten receivers per dot")
    d["annotation"].update(route=route.name, graph_sha256=digest(route/"graph.json"))
    if step is not None:
        old = d["step_ps"]
        stop = d["source"]["stop_ps"]
        line = f".tran {old}p {stop}p 0 {old}p"
        if not 0 < step <= old or d["deck"].count(line) != 1:
            raise ValueError("expected a smaller positive timestep")
        d["deck"] = d["deck"].replace(line, f".tran {step}p {stop}p 0 {step}p")
        d["step_ps"] = step
    return tune(d, ladder, clk2=clk2)


def handoffs(d, traces):
    """Compare the last new launch to the first old result at the receiver pins."""
    graph = d["graph"]
    truth = [expected(graph, word) for word in d["source"]["words"]]
    products = [n["id"] for n in graph["nodes"] if n["level"] == 1]
    stamps = {}
    for bank, ids in (("tx", graph["inputs"]), ("products", products),
                      ("outputs", graph["outputs"]), ("receivers", graph["outputs"])):
        rows = []
        for j, i in enumerate(ids):
            pair = [f"t{i}", f"n{i}"]
            if bank == "receivers" and not d["annotation"].get("ideal"):
                pair = [f"pin_xrx{j}_one", f"pin_xrx{j}_zero"]
            try:
                pulses = events(pair, traces)
            except ValueError:
                return dict(incomplete=pair)
            if [bit for _, _, bit in pulses] != [row[i] for row in truth]:
                return dict(unordered=pair)
            rows.append([t for t, _, _ in pulses])
        stamps[bank] = list(zip(*rows, strict=True))
    result = []
    for j in range(1, len(truth)):
        gate = stamps["outputs"][j-1]
        rx = stamps["receivers"][j-1]
        row = dict(new_launch=j, old_output_ps=[min(gate), max(gate)],
                   old_rx_ps=[min(rx), max(rx)], first_rx_bit=rx.index(min(rx)))
        for bank in ("tx", "products"):
            new = stamps[bank][j]
            row[bank] = dict(pairs=len(new), rise_ps=[min(new), max(new)],
                             skew_ps=round(max(new)-min(new), 3),
                             lead_gate_ps=round(min(gate)-max(new), 3),
                             lead_rx_ps=round(min(rx)-max(new), 3),
                             before_first_rx=sum(t < min(rx) for t in new),
                             before_last_rx=sum(t < max(rx) for t in new))
        result.append(row)
    return result


def timing_quality(d, time, values, traces):
    """Check for complete low intervals and count all rising and falling edges."""
    vdd = d["supply_v"]
    count = len(d["source"]["words"])
    banks = [*d["pins"]["leaves"], [p for bank in d["pins"]["spines"] for p in bank]]
    failures, levels = {}, []
    for group in banks:
        pulse_widths, peaks = [], []
        for name in group:
            mid = traces[name]
            low = edges(time, values[name], .1*vdd)
            if (len(low["rise_ps"]) != count or len(low["fall_ps"]) != count or
                    len(mid["rise_ps"]) != count or len(mid["fall_ps"]) != count):
                failures[name] = "incomplete 10% or 50% crossings"
            else:
                pulse_widths.extend(widths(mid))
                peaks.extend((peak, name) for peak in mid["peak_v"])
        stat = dict(pins=len(group))
        if pulse_widths:
            peak, pin = min(peaks)
            stat.update(min_peak_v=peak, weakest=pin,
                        width_ps=[min(pulse_widths), max(pulse_widths)])
        levels.append(stat)
    return dict(leaves=levels[:-1], taps=levels[-1], failures=failures)


def shared_inputs(d, traces):
    """Measure clock skew among root sinks and operand skew at both launchers."""
    src = d["source"]
    roots = [src["rise_ps"] + j*src["period_ps"] for j in range(len(src["words"]))]
    arrivals = [traces[p]["rise_ps"] for p in d["roots"]]
    if len(arrivals) != 8 or any(len(row) != len(roots) for row in arrivals):
        return dict(error="incomplete root deliveries")
    delays = [t-root for row in arrivals for t, root in zip(row, roots)]
    skew = [max(times)-min(times) for times in zip(*arrivals)]
    branches = []
    for bit in range(64):
        a, b = [traces[f"pin_xtx{j}_d"] for j, v in enumerate(d["tx_bits"]) if v == bit]
        values = [(w >> bit) & 1 for w in src["words"]]
        for key, edge in (("rise_ps", 1), ("fall_ps", -1)):
            expected_count = sum(y-x == edge for x, y in zip(values, values[1:]))
            if any(len(node[key]) != expected_count for node in (a, b)):
                return dict(error=f"incomplete D crossing at bit {bit}")
            branches.extend((abs(x-y), bit) for x, y in zip(a[key], b[key]))
    worst, bit = max(branches, default=(0, None))
    return dict(clock_sinks=len(arrivals), clock_delay_ps=[round(min(delays), 3), round(max(delays), 3)],
                clock_skew_ps=[round(t, 3) for t in skew],
                d_changes=len(branches), d_max_skew_ps=round(worst, 3), d_max_skew_bit=bit)


def measure(d, dest, *, start_ps=None):
    """Optionally audit a burst after reset while retaining absolute sample times."""
    result = report(d, dest, start_ps=start_ps)
    time, values = read_raw(dest/"trace.raw", d["source"]["stop_ps"])
    time, values = window(time, values, start_ps)
    traces = {name:edges(time, volts, d["supply_v"]*.5) for name, volts in values.items()}
    details = timing_quality(d, time, values, traces)
    result["handoffs"] = handoffs(d, traces)
    result["timing"] = details
    if "tx_bits" in d and not d["annotation"].get("ideal"):
        result["shared_inputs"] = shared_inputs(d, traces)
        if "error" in result["shared_inputs"]:
            result["errors"]["shared_inputs"] = 1
            result["verdict"] = "fail"
    if details["failures"]:
        result["errors"]["timing_reset"] = len(details["failures"])
        result["verdict"] = "fail"
    result["data_extrema"] = extrema(time, values, traces)
    if any(key.endswith("_incomplete") for key in result["errors"]):
        result["high_at_stop_v"] = {
            pin:round(volts[-1], 5) for pin, volts in values.items()
            if volts[-1] > .1*d["supply_v"] and
            re.fullmatch(r"[tn]\d+|pin_xg\d+_[abc][tf]|pin_xrx\d+_(one|zero)", pin)}
    g = d["graph"]
    result["coverage"] = dict(
        drivers=len(g["inputs"])+len(g["nodes"]),
        gate_input_pairs=sum(len(n["args"]) for n in g["nodes"]),
        receivers=len(g["outputs"]), transmitters=len(d["groups"]),
        gates=Counter(n["op"] for n in g["nodes"]),
        assists=sum(len(bank) for bank in d["pins"]["leaves"]))
    if not d["annotation"].get("ideal"):
        if (result["quality"]["logic_inputs"]["groups"] != result["coverage"]["gate_input_pairs"]
                or result["quality"]["receiver_inputs"]["groups"] != result["coverage"]["receivers"]):
            raise ValueError("missing sink signal coverage")
    return result


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("name")
    p.add_argument("--period", type=int, required=True)
    p.add_argument("--offset", type=int, default=70)
    p.add_argument("--count", type=int, default=6)
    p.add_argument("--corner", choices=("tt", "ff", "ss"), default="tt")
    p.add_argument("--step", type=int, help="reduce the maximum transient timestep in ps")
    p.add_argument("--ladder", type=int, nargs="+", default=())
    p.add_argument("--clk2", type=int)
    p.add_argument("--route", type=Path, default=ROUTE.parent/"dot4_inset")
    p.add_argument("--scratch", type=Path, default=BUILD, help="directory for SPICE files and traces")
    p.add_argument("--nominal", action="store_true")
    p.add_argument("--coupled", action="store_true")
    p.add_argument("--measure-only", action="store_true")
    p.add_argument("--archive", action="store_true", help="replace the matching evidence file")
    args = p.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.name):
        p.error("choose a plain directory name")
    d = dot_design(args.route, args.period, args.offset, args.ladder, args.clk2,
                   args.nominal, args.coupled, args.count, args.corner, args.step)
    dest = args.scratch / args.name
    if not args.measure_only:
        stage(d, dest)
        print(dest, d["source"], flush=True)
        simulate(dest)
    outcome = measure(d, dest)
    text = json.dumps(outcome, indent=2, allow_nan=False)+"\n"
    (dest/"results.json").write_text(text)
    if args.archive:
        (HERE/"evidence"/f"{args.name}.json").write_text(text)
    print(outcome["verdict"], outcome["errors"], outcome["common_q_bands_ps"])
    return int(outcome["verdict"] != "pass")


if __name__ == "__main__":
    raise SystemExit(main())
