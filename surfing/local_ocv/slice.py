"""Pair clock-duty settings on the loaded cone feeding a folded full adder."""

from argparse import ArgumentParser
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from surfing.compact_rc.dot import dot_design, simulate, stage
from surfing.compact_rc.measure import extrema, guards
from surfing.extracted.check import gate_inputs, issue, tx_holds
from surfing.extracted.cone import check_cone, cone
from surfing.local_ocv.run import PERIOD, ROUTE, clock, probe, save, simulate_sample
from surfing.tile.measure import expected
from surfing.tile.trace import edges, events, payload_sha256, read_raw, widths

TARGETS = (153, 154)
HIGH_PS = (340, 370)
STOP = 2920


def cut(d, high):
    routing = json.loads((ROUTE/"graph.json").read_text())
    selected = [g for g in d["graph"]["nodes"] if g["id"] in TARGETS]
    if ([g["op"] for g in selected] != ["smaj", "sxor3"]
            or any(g["args"] != [115, 118, 121] for g in selected)):
        raise ValueError("expected the folded adder driven by products 115, 118 and 121")
    c = cone(clock(d, high), routing, TARGETS, STOP)
    deck = c["deck"].replace(".control", ".save v(b0_0) v(b0_1) v(b0_2)\n.control")
    return dict(c, deck=deck, source=dict(c["source"], stop_ps=STOP))


def join(gate, traces):
    """Use all three operand pulses when measuring XOR overlap with its assist."""
    inputs = [events(pair, traces) for _, pair in gate_inputs(gate)]
    pulse = traces[f"f{gate['id']}"]
    timing = zip(pulse["rise_ps"], pulse["fall_ps"], strict=True)
    phase, overlap = [], []
    for (start, stop), ports in zip(timing, zip(*inputs, strict=True), strict=True):
        latest = max(t for t, _, _ in ports)
        earliest_end = min(t+w for t, w, _ in ports)
        phase.append(round(latest-start, 3))
        overlap.append(round(min(earliest_end, stop)-max(latest, start), 3))
    return dict(latest_input_minus_assist_ps=phase, shared_high_ps=overlap)


def analyze(c, dest):
    t, v = read_raw(dest/"trace.raw", STOP)
    vdd = c["supply_v"]
    traces = {k:edges(t, values, vdd/2) for k, values in v.items()}
    src = c["source"]
    truth = [expected(c["graph"], word) for word in src["words"]]
    roots = [src["rise_ps"]+i*PERIOD for i in range(len(truth))]
    a = c["annotation"]
    high = a["root_high_ps"]
    if traces["clk"]["rise_ps"] != roots or widths(traces["clk"]) != [high]*len(roots):
        raise ValueError("wrong root clock")
    checks = check_cone(c["graph"], truth, t, v, traces, vdd, False)
    fails = {pin:reason for name in ("drivers", "sinks")
             for pin, reason in checks[name]["failures"].items()}
    ordered_data = not fails
    timing = [pin for pin in traces if re.fullmatch(r"f\d+|b0_[012]", pin)]
    peaks = []
    for pin in timing:
        low = edges(t, v[pin], .1*vdd)
        pulse = traces[pin]
        if any(len(shape[field]) != len(roots)
               for shape in (low, pulse) for field in ("rise_ps", "fall_ps")):
            fails[pin] = "wrong pulse count"
        elif reason := issue([pin], v, traces, vdd):
            fails[pin] = reason
        peaks.extend((value, pin, i) for i, value in enumerate(pulse["peak_v"]))
    margins = []
    for tx, group in enumerate(c["groups"]):
        fast = f"f{group[0]}"
        if fast not in traces:
            continue
        pin = f"pin_xtx{tx}_d"
        bits = [row[group[0]] for row in truth]
        gaps = guards(t, v[pin], v[fast], bits, roots, PERIOD, vdd)
        if (gaps is None or any(min(gap) < 0 for gap in gaps) or
                tx_holds(t, v[pin], edges(t, v[fast], .1*vdd), bits, vdd) is not None):
            fails[pin] = "D unstable at launch"
        margins.extend(gaps or [])
    if (checks["drivers"]["pairs"], checks["sinks"]["pairs"], len(timing)) != (17, 12, 14):
        raise ValueError("unexpected cone coverage")
    volts, pin, index = min(peaks)
    xor = next(g for g in c["graph"]["nodes"] if g["id"] == 154)
    timing_stats = {}
    if ordered_data and fails.get("f154") in (None, "runt"):
        timing_stats = join(xor, traces)
        timing_stats["xor_rise_after_root_ps"] = [
            round(start-root, 3) for (start, _, _), root in
            zip(events(["t154","n154"], traces), roots, strict=True)]
    row = dict(seed=a.get("mismatch_seed"), high_ps=high, errors=fails,
               min_setup_ps=min((s for _,s in margins), default=None),
               min_hold_ps=min((h for h,_ in margins), default=None),
               weakest_timing=dict(v=volts, pin=pin, launch=index),
               **timing_stats, **extrema(t, v, traces),
               samples_sha256=payload_sha256(dest/"trace.raw"),
               deck_sha256=sha256(c["deck"].encode()).hexdigest())
    if "readback" in a:
        row.update(local_sha256=sha256(c["cell_files"]["local.spice"].encode()).hexdigest(),
                   readback=a["readback"])
    return row


def compare(shared, rows):
    """Require a faithful zero-draw control and pair only identical device samples."""
    if len(rows) < 4 or len(rows) % 2:
        raise ValueError("missing duty pair")
    reference = rows[0]
    if reference["seed"] != 0 or reference["high_ps"] != HIGH_PS[0]:
        raise ValueError("missing zero-draw control")
    for key in ("errors", "weakest_timing", "lowest_peak", "highest_trough",
                "latest_input_minus_assist_ps", "shared_high_ps", "xor_rise_after_root_ps"):
        if shared[key] != reference[key]:
            raise ValueError(f"zero-draw control changed {key}")
    for seed, (first, second) in enumerate(zip(rows[::2], rows[1::2], strict=True)):
        if ((first["high_ps"], second["high_ps"]) != HIGH_PS
                or first["seed"] != seed or second["seed"] != seed
                or first["local_sha256"] != second["local_sha256"]
                or first["readback"] != second["readback"]):
            raise ValueError(f"unpaired devices at seed {seed}")
    return {str(high): dict(passes=sum(not r["errors"] for r in group),
                            min_timing_v=min(r["weakest_timing"]["v"] for r in group),
                            min_data_v=min(r["lowest_peak"]["v"] for r in group),
                            worst_reset_v=max(r["highest_trough"]["v"] for r in group),
                            min_hold_ps=min(r["min_hold_ps"] for r in group),
                            min_setup_ps=min(r["min_setup_ps"] for r in group),
                            min_shared_high_ps=min((min(r["shared_high_ps"]) for r in group
                                                    if "shared_high_ps" in r), default=None))
            for high, group in zip(HIGH_PS, (rows[2::2], rows[3::2]), strict=True)}


def zero_draw(root):
    """Reject model substitutions that change an otherwise nominal waveform."""
    t, a = read_raw(root/"shared/trace.raw", STOP)
    u, b = read_raw(root/f"s0_h{HIGH_PS[0]}/trace.raw", STOP)
    if t != u or a.keys() != b.keys():
        raise ValueError("different zero-draw signals or sample times")
    delta, pin = max((abs(x-y), name) for name in a for x,y in zip(a[name], b[name], strict=True))
    if delta > 1e-6:
        raise ValueError(f"zero-draw discrepancy on {pin}: {delta} V")
    return dict(signals=len(a), samples=len(t), max_abs_v=delta, pin=pin)


def pair(cuts, table, seed, root, review):
    rows = []
    for high, nominal in zip(HIGH_PS, cuts, strict=True):
        dest = root/f"s{seed}_h{high}"
        sample = simulate_sample(nominal, table, seed, dest, review)
        row = analyze(sample, dest)
        rows.append(row)
        save(dest/"result.json", row)
        print(row["weakest_timing"], row["errors"], flush=True)
    return rows, sample["annotation"]


def refine(root, review):
    """Check the first seed's small voltage margin at a finer transient resolution."""
    d = dot_design(ROUTE, PERIOD, 70, (), coupled=False, count=3, step=2)
    cuts = [cut(d, high) for high in HIGH_PS]
    table = probe(cuts[0], root/"probe")
    samples, _ = pair(cuts, table, 1, root, review)
    return dict(step_ps=d["step_ps"], samples=samples)


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("dest", type=Path)
    p.add_argument("--seeds", type=int, default=6)
    p.add_argument("--measure-only", action="store_true")
    args = p.parse_args()
    if args.seeds < 1:
        p.error("use at least one nonzero seed")
    os.nice(max(0, 15-os.nice(0)))
    d = dot_design(ROUTE, PERIOD, 70, (), coupled=False, count=3)
    cuts = [cut(d, high) for high in HIGH_PS]
    c = cuts[0]
    table = probe(c, args.dest/"probe")
    dest = args.dest/"shared"
    if not args.measure_only:
        stage(c, dest)
        simulate(dest)
    if ((dest/"run.sp").read_text() != c["deck"]
            or any((dest/name).read_text() != data for name,data in c["cell_files"].items())
            or (dest/"models.spice").read_bytes() != (args.dest/"probe/models.spice").read_bytes()):
        raise ValueError("stale shared-card control")
    control = analyze(c, dest)
    with (dest/"trace.raw").open("rb") as f:
        version = re.search(rb"ngspice-[\d.]+", f.read(512))[0].decode()
    rows = []
    for seed in range(args.seeds+1):
        samples, a = pair(cuts, table, seed, args.dest, args.measure_only)
        rows.extend(samples)
    fine = refine(args.dest/"fine", args.measure_only)
    for coarse, detail in zip(rows[2:4], fine["samples"], strict=True):
        if coarse["local_sha256"] != detail["local_sha256"] or coarse["readback"] != detail["readback"]:
            raise ValueError("different devices in the finer-step test")
    result = dict(route=ROUTE.name, corner=d["corner"], supply_v=d["supply_v"],
                  temperature_c=d["temperature_c"], step_ps=d["step_ps"], source=c["source"],
                  logic_cells=list(TARGETS), active_cells=c["active_cells"], load_cells=c["load_cells"],
                  graph_sha256=d["annotation"]["graph_sha256"], spef_sha256=d["annotation"]["spef_sha256"],
                  devices=a["devices"], bins=a["bins"], ngspice=version,
                  model_pins_sha256=a["model_pins_sha256"], fine=fine,
                  shared=control, zero_draw=zero_draw(args.dest), summary=compare(control, rows), samples=rows)
    save(args.dest/"summary.json", result)
    print(result["summary"])
    return int(any(row["errors"] for row in [*rows, *fine["samples"]]))


if __name__ == "__main__":
    raise SystemExit(main())
