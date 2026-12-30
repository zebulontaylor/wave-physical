"""Clock the 64 input latches and 40 capture flops from the same TT root."""

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact import launch
from surfing.lean import connected as lean, family
from surfing.readout import measure, replay
from surfing.reference import hd
from surfing.reference.measure import band
from surfing.sync.check import check_changes, slews, transitions
from surfing.tile import run, trace
from surfing.tile.measure import span

PERIOD = replay.PERIOD
VDD = measure.VDD
USEFUL = 6
DRAIN = 3
PROFILE = "inset_gds"
FRONT = dict(group=8, high=225, clk_ps=80, wire=6, spine=8, offset=-165)
# One or two clock pins per branch. Each row specifies the output bits
# within a sum and the wire load in fF on each successive inverter.
CHAINS = [
    ((0, 1), (5, 2)),
    ((2, 3), (5, 2)),
    ((4, 5), (12, 12, 2, 2)),
    ((6,), (12, 12, 2, 4)),
    ((7, 9), (11, 11, 2, 2, 2, 2, 2, 2)),
    ((8,), (15, 15, 5, 5, 2, 2, 2, 4)),
]


def boundary():
    """Each even chain preserves positive clock polarity at the DFFs."""
    lines, clocks, q = [], [None] * 40, [None] * 40
    for branch, (indices, loads) in enumerate(CHAINS * 4):
        source = "clk"
        if len(loads) % 2:
            raise ValueError("inverted capture clock")
        for j, cap in enumerate(loads):
            dest = f"cap{branch}_{j}"
            lines += [f"X{dest} {source} 0 0 vdd vdd {dest} clkinv_4", f"C{dest} {dest} 0 {cap}f"]
            source = dest
        lines.append(f".save v({source})")
        for index in indices:
            bit = branch // len(CHAINS) * 10 + index
            pin = f"out{bit}"
            lines += [
                f"X{pin} {source} q{bit} 0 0 vdd vdd {pin} dfxtp_1",
                f"C{pin} {pin} 0 6f",
                f".save v({pin})",
            ]
            clocks[bit] = source
            q[bit] = pin
    if any(x is None for x in clocks + q):
        raise ValueError("missing capture bit")
    return lines, clocks, q


def two_groups(dots=4):
    """Give bits 0–6 a shared buffer per four sinks and bits 7–9 a longer shared delay."""
    lines, clocks, outputs = [], [], []

    def stage(source, node, cell, load):
        lines.extend([f"X{node} {source} 0 0 vdd vdd {node} {cell}", f"C{node} {node} 0 {load}f"])
        return node

    for dot in range(dots):
        for group, groups in enumerate((((0, 1), (2, 3)), ((4, 5), (6,)), ((7, 8), (9,)))):
            stem = f"branch{dot}_{group}"
            if group < 2:
                root = stage("clk", stem, "clkbuf_4", 5)
            else:
                root = "clk"
                for k, cap in enumerate((9, 9, 2, 2, 2, 3)):
                    root = stage(root, f"{stem}_{k}", "clkinv_4", cap)
            for leaf, bits in enumerate(groups):
                name = f"cap{dot}_{group}_{leaf}"
                local = stage(root, name + "b", "clkinv_4", 1)
                stage(local, name, "clkinv_4", 2 if len(bits) == 2 else 3.4)
                lines.append(f".save v({name})")
                for i in bits:
                    bit = 10 * dot + i
                    pin = f"out{bit}"
                    lines.extend(
                        [
                            f"X{pin} {name} q{bit} 0 0 vdd vdd {pin} dfxtp_1",
                            f"C{pin} {pin} 0 6f",
                            f".save v({pin})",
                        ]
                    )
                    clocks.append(name)
                    outputs.append(pin)
    if outputs != [f"out{i}" for i in range(10 * dots)]:
        raise ValueError("missing or reordered capture bit")
    return lines, clocks, outputs


def extend(base):
    """Clock the held last operand three more times to retire the six useful words."""
    src = base["source"]
    words = src["words"]
    if len(words) != USEFUL or src["period_ps"] != PERIOD or words[0] != 0:
        raise ValueError("unexpected input sequence")
    padded = words + [words[-1]] * DRAIN

    def stimulus(sequence):
        times = [src["rise_ps"] + i * PERIOD for i in range(len(sequence))]
        return "\n".join(run.stimuli(range(64), sequence, times, PERIOD, VDD))

    stop = src["stop_ps"] + DRAIN * PERIOD
    tran = f'tran {base["step_ps"]}p {src["stop_ps"]}p 0 '
    if base["deck"].count(stimulus(words)) != 1 or base["deck"].count(tran) != 1:
        raise ValueError("unexpected root or simulation period")
    text = base["deck"].replace(stimulus(words), stimulus(padded))
    text = text.replace(tran, f'tran {base["step_ps"]}p {stop}p 0 ')
    return dict(base, deck=text, source=dict(src, words=padded, stop_ps=stop))


def circuit(kind="cut2"):
    if kind not in ("cut2", "tail3_w095"):
        raise ValueError("unknown tile")
    d = launch.interface(extend(lean.circuit(kind, PERIOD)), **FRONT)
    lines, clocks, q = boundary() if kind == "cut2" else two_groups()
    net = "\n".join([*lines, ".save v(clear)", ".control"])
    text = d["deck"].replace(".control", net)
    if text.count(" dfxtp_1\n") != 40 or text.count(".control") != 1:
        raise ValueError("wrong capture block")
    return dict(
        d,
        deck=text,
        kind=kind,
        static=d["static"] + q + ["clear"],
        capture_clocks=clocks,
        capture_q=q,
        probes=list(dict.fromkeys(clocks + q + ["clear"])),
    )


# Observe all forty registered bits together at +4T+200 ps from launch.
READ = PERIOD + 200


def observations(d, time, signals):
    """Retain local pin crossings and the sampled 10/90% intervals around each read."""
    roots = replay.roots(d)
    leaves = set(d["capture_clocks"])
    data = d["pins"]["q"]
    pins = ["clear", "clk", *sorted(leaves), *data, *d["capture_q"]]
    pins.extend(pin for pair in d["pins"]["outputs"] for pin in pair)
    half = {pin: trace.edges(time, signals[pin], VDD / 2) for pin in pins}
    if any(signals[q][0] > 0.1 * VDD for q in data):
        raise ValueError("receiver failed to clear")
    for leaf in leaves:
        for threshold in (0.1, 0.9):
            full = trace.edges(time, signals[leaf], VDD * threshold)
            if [bit for _, bit in transitions(full)] != [1, 0] * len(roots):
                raise ValueError(f"runt pulse on {leaf}")
    slew = {pin: slews(time, signals[pin], VDD) for pin in sorted(leaves | set(data))}
    windows = {}
    for pin, q, clock in zip(data, d["capture_q"], d["capture_clocks"], strict=True):
        for node, times in (
            (pin, half[clock]["rise_ps"]),
            (q, [r + d.get("read_delay_ps", READ) for r in roots]),
        ):
            windows[node] = [
                [value, round(a, 3), round(b, 3)]
                for value, a, b in (band(time, signals[node], t, VDD) for t in times)
            ]
    return dict(
        half=half, slew_ps={k: [round(x, 3) for x in v] for k, v in slew.items()}, windows=windows
    )


def interval(evidence, pin, j, stamp, want):
    """Cross-check the sampled stable interval against the 50% pin transitions."""
    value, a, b = evidence["windows"][pin][j]
    events = transitions(evidence["half"][pin])
    before = [(t, bit) for t, bit in events if t <= stamp]
    after = [t for t, bit in events if t > stamp]
    if (
        not 0 <= a < stamp < b
        or value != want
        or before
        and (before[-1][1] != want or before[-1][0] > a)
        or after
        and after[0] < b
    ):
        raise ValueError(f"bad D or Q at {pin}, clock {j}")
    return value, a, b


def read_bank(d, evidence, *, bits=40, drain=DRAIN, useful=None):
    """Check all clocks and intersect port windows for the useful results.

    The first valid result follows root edge 0 by `drain` clock intervals.
    If extra clocks follow the requested burst, keep checking the held value.
    """
    roots = replay.roots(d)
    words = d["source"]["words"]
    if len(d["capture_q"]) != bits:
        raise ValueError("wrong bank width")
    mask = (1 << bits) - 1
    if "expected" in d:
        expected = d["expected"]
        if len(expected) != len(words) or any(
            type(v) is not int or not 0 <= v <= mask for v in expected
        ):
            raise ValueError("wrong expected width or result count")
    else:
        expected = [run.graph.reference(d.get("name", "tile"), word) & mask for word in words]
    count = len(words)
    outputs = count - drain
    if useful is None:
        useful = outputs
    if drain < 1 or not 1 <= useful <= outputs:
        raise ValueError("invalid drain or useful result count")
    if words[useful:] != [words[useful - 1]] * (count - useful):
        raise ValueError("final clocks must hold the last operand")
    if list(expected[useful:]) != [expected[useful - 1]] * (count - useful):
        raise ValueError("final clocks must repeat the last result")
    levels = [0] * drain + list(expected[:outputs])
    period = d["source"]["period_ps"]
    delay = d.get("read_delay_ps", READ)
    reads = [r + delay for r in roots]
    leaves = list(dict.fromkeys(d["capture_clocks"]))
    half = evidence["half"]
    if (
        half["clk"]["rise_ps"] != roots
        or trace.widths(half["clk"]) != [d.get("high_ps", FRONT["high"])] * count
        or transitions(half["clear"]) != [(115, 0)]
    ):
        raise ValueError("bad root or receiver clear")
    metrics = dict(high=[], low=[], clock_slew=[], data_slew=[], setup=[], hold=[], cq=[])
    clocks = {}
    # A powered upstream driver shifts the entire local clock window. Keep
    # the same nominal delay for every edge, including the first pulse.
    insertion = d.get("insertion_ps", 0)
    for leaf in leaves:
        edges = half[leaf]
        actual = clocks[leaf] = edges["rise_ps"]
        slopes = evidence["slew_ps"][leaf]
        if (
            not all(0 < t - r - insertion < period for t, r in zip(actual, roots, strict=True))
            or min(edges["peak_v"]) < 0.9 * VDD
            or len(slopes) != 2 * count
        ):
            raise ValueError(f"wrong clock at {leaf}")
        metrics["high"].extend(trace.widths(edges))
        metrics["low"].extend(t - f for t, f in zip(actual[1:], edges["fall_ps"][:-1], strict=True))
        metrics["clock_slew"].extend(slopes)
    rows = []
    for j, root in enumerate(roots):
        rows.append(
            dict(
                launch=j - drain if drain <= j < drain + useful else None,
                root_ps=root,
                read_ps=reads[j],
                word=0,
                begin_ps=max(v[j] for v in clocks.values()),
                end_ps=d["source"]["stop_ps"],
                setup_ps=reads[j],
                hold_ps=reads[-1],
                latest_settle_ps=0,
            )
        )

    bit_stats, rails = [], []
    setup50, hold50 = [], []
    for bit, (pin, q, clock, pair) in enumerate(
        zip(d["pins"]["q"], d["capture_q"], d["capture_clocks"], d["pins"]["outputs"], strict=True)
    ):
        samples = clocks[clock]
        stream = trace.events(pair, half)
        if [x[2] for x in stream] != [w >> bit & 1 for w in expected] or min(
            v for node in pair for v in half[node]["peak_v"]
        ) < 0.9 * VDD:
            raise ValueError(f"wrong output pulse on {pair}")
        rails.extend(x[1] for x in stream)
        events = transitions(half[pin])
        slopes = evidence["slew_ps"][pin]
        if len(slopes) != len(events) or any(t <= samples[0] for t, _ in events):
            raise ValueError(f"unexpected transition on {pin}")
        metrics["data_slew"].extend(slopes)
        held = [word >> bit & 1 for word in levels]
        # Startup clocks initialize the unreset output flops before useful work.
        metrics["cq"].extend(check_changes(q, half[q], held, samples, reads))
        # Extra clocks repeat the last operand without further latch changes.
        check_changes(pin, half[pin], held, [0] * drain + [x[0] for x in stream[:outputs]], samples)
        setup, hold = [], []
        for j, (edge, read, want) in enumerate(zip(samples, reads, held, strict=True)):
            _, a, b = interval(evidence, pin, j, edge, want)
            actual, start, end = interval(evidence, q, j, read, want)
            setup.append(round(edge - a, 3))
            hold.append(round(b - edge, 3))
            setup50.extend(edge - t for t, _ in events if t < edge)
            hold50.extend(t - edge for t, _ in events if t > edge)
            row = rows[j]
            row["setup_ps"] = min(row["setup_ps"], setup[-1])
            row["hold_ps"] = min(row["hold_ps"], hold[-1])
            row["word"] |= actual << bit
            row["begin_ps"] = max(row["begin_ps"], start)
            row["end_ps"] = min(row["end_ps"], end)
            row["latest_settle_ps"] = round(max(row["latest_settle_ps"], start - edge), 3)
        bit_stats.append(
            dict(
                bit=bit,
                clock=clock,
                setup_ps=min(setup),
                hold_ps=min(hold),
                delay_ps=span([t - r for t, r in zip(samples, roots, strict=True)]),
            )
        )
        metrics["setup"].extend(setup)
        metrics["hold"].extend(hold)
    for row, want in zip(rows, levels, strict=True):
        if row["word"] != want or not row["begin_ps"] < row["read_ps"] < row["end_ps"]:
            raise ValueError(f"no common {bits}-bit read")
    budget = d.get("capture_budget", measure.budgets("one"))
    if not all(metrics.values()):
        raise ValueError("missing capture measurements or no changing output")
    measured = {k: span(v) for k, v in metrics.items()}
    margins = measure.margins(budget, measured)
    # Crossing-to-crossing timing uses the Liberty 50% reference points.
    # Keep the stricter sampled 10/90% checks above for the decision.
    half_margin = dict(
        setup=round(min(setup50) - budget["setup"], 3), hold=round(min(hold50) - budget["hold"], 3)
    )
    common = [
        round(max(x["begin_ps"] - roots[i] for i, x in enumerate(rows[drain : drain + useful])), 3),
        round(min(x["end_ps"] - roots[i] for i, x in enumerate(rows[drain : drain + useful])), 3),
    ]
    return dict(
        measured_ps=measured,
        budget_ps=budget,
        margin_ps=margins,
        half_supply_margin_ps=half_margin,
        bits=bit_stats,
        rail_width_ps=span(rails),
        rail_pulses=len(rails),
        capture=rows,
        common_ps=common,
        read_ps=drain * period + delay,
        passed=min(margins.values()) >= 0,
    )


def price(d):
    """Replace the original 104-flop allowance with exactly the simulated cells."""
    hd_area = json.loads((run.SURF / "area/hd.json").read_text())
    sizes = hd_area["cells"]
    dense = json.loads((run.SURF / "area/dense.json").read_text())
    kind = d["kind"].removesuffix("_w095")
    base = dense["designs"][kind + "_inset"]
    original = lean.circuit(kind, PERIOD)["deck"]
    if kind == "tail3":
        if (
            original.count("inv wn=1.15") != 96
            or original.replace("inv wn=1.15", "inv wn=0.95") != lean.circuit(d["kind"], PERIOD)["deck"]
        ):
            raise ValueError("unexpected spine trim")
    if base["deck_sha256"] != replay.digest(original.encode()) or base[
        "extracted_replacements_sha256"
    ] != {
        key: replay.digest(text.encode())
        for key, text in family.cells(**family.PROFILES[PROFILE]).items()
    }:
        raise ValueError("stale compact cell inventory")
    masters = {"clkbuf_4", "clkinv_4", "dlxtn_1", "dfxtp_1"}
    counts = Counter(
        line.split()[-1]
        for line in d["deck"].splitlines()
        if line.startswith("X") and line.split()[-1] in masters
    )
    site = hd_area["width_um"] * hd_area["height_um"]
    latch = json.loads((launch.HERE / "constraints.json").read_text())
    areas = {
        k: round(n * (latch["area_um2"] if k == "dlxtn_1" else site * sizes[k]["sites"]), 4)
        for k, n in counts.items()
    }
    priced = round(base["deck_um2"] + sum(areas.values()), 4)
    reserve = base["area_um2"]["clock"]
    budget = dense["controls"]["pipe2d"]["parity_at_480ps_um2"]
    return dict(
        deck_um2=base["deck_um2"],
        counts=counts,
        added_um2=areas,
        modeled_um2=priced,
        distribution_reserve_um2=reserve,
        total_um2=round(priced + reserve, 4),
        pipe2d_parity_um2=budget,
        headroom_um2=round(budget - priced - reserve, 4),
    )


def run_tile(dest, kind="cut2"):
    d = circuit(kind)
    print(price(d), flush=True)
    launch.simulate(d, dest, cells=family.cells(**family.PROFILES[PROFILE]))


def libraries():
    """Reuse the launch pilot's models and replace only the arithmetic cell library."""
    launch_pilot = json.loads((launch.HERE / "pilot.json").read_bytes())
    cells = family.cells(**family.PROFILES[PROFILE])
    return launch_pilot["includes_sha256"] | {
        name: replay.digest(view.encode()) for name, view in cells.items()
    }


def collect(work, kind="cut2"):
    d = circuit(kind)
    log = (work / "run.log").read_text().lower()
    if any(key in log for key in ("warning", "error", "aborted")):
        raise ValueError(f"see {work}/run.log for ngspice diagnostics")
    if {p.name: hd.digest(p) for p in work.glob("*.spice")} != libraries():
        raise ValueError("unexpected library in integrated run")
    failures = {}
    try:
        tile = run.measure(d, work, check_storage=False)
    except run.Reject as exc:
        tile = exc.report
        failures["pulses"] = exc.failure
    keep = (
        "source",
        "deck_sha256",
        "includes_sha256",
        "samples_sha256",
        "step_ps",
        "supply_v",
        "temperature_c",
        "ngspice",
        "samples",
        "supply_energy_pj",
        "levels",
        "overlap",
    )
    report = {k: tile[k] for k in keep if k in tile}
    report.update(kind=kind, profile=PROFILE, area=price(d), frontend=d["frontend"])
    try:
        report["input"] = launch.observations(d, work)
        report["launch"] = launch.qualify(report["input"])
        if not report["launch"]["passed"]:
            failures["launch"] = "negative latch or TX margin"
    except ValueError as exc:
        failures["launch"] = str(exc)

    time, signals = trace.read_raw(work / "trace.raw", d["source"]["stop_ps"])
    evidence = observations(d, time, signals)
    try:
        report["output"] = read_bank(d, evidence)
        if not report["output"]["passed"]:
            failures["capture"] = "negative local margin"
    except ValueError as exc:
        failures["capture"] = str(exc)
    dynamic = [pin for pin in signals if pin.startswith(("t", "n", "f", "cap", "sp", "lc", "clk"))]
    dynamic.extend(pin for group in d["pins"]["spines"] for pin in group)
    # Allow the three held operands to cross the entire tile. The tail ends
    # after the last sample above 10% on any data, timing or clock pulse.
    last = max(i for pin in dynamic for i, v in enumerate(signals[pin]) if v > 0.1 * VDD)
    quiet = round(time[-1] - time[min(last + 1, len(time) - 1)], 3)
    if quiet <= 0:
        failures["drain"] = "no quiet tail"
    report["tail"] = dict(
        quiet_ps=quiet,
        monitored_pins=len(dynamic),
        data_pairs=len(d["graph"]["inputs"]) + len(d["graph"]["nodes"]),
        timing_pins=sum(map(len, d["pins"]["leaves"])),
    )
    report.update(failures=failures, passed=not failures)
    payload = json.dumps(evidence, separators=(",", ":"), allow_nan=False) + "\n"
    report["events_sha256"] = replay.digest(payload.encode())
    (work / "pins.json").write_text(payload)
    (work / "results.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--simulate", action="store_true", help="use a new directory for ngspice")
    parser.add_argument("--kind", choices=("cut2", "tail3_w095"), default="cut2")
    args = parser.parse_args()
    if args.simulate:
        run_tile(args.work, args.kind)
    report = collect(args.work, args.kind)
    for key in ("launch", "output"):
        row = report.get(key, {})
        print(key, row.get("margin_ps", row.get("slack_ps")))
    print("PASS" if report["passed"] else report["failures"], args.work / "results.json")
    raise SystemExit(int(not report["passed"]))
