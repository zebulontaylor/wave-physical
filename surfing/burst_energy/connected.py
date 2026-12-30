"""Retire the same pair of half words at k=3 while suppressing arithmetic launches during drain."""

import gzip
import json
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

from surfing.burst_clock.generator import DEFAULT_TRIM, Trim
from surfing.burst_energy import adapter, audit, timing
from surfing.dot8 import bench, measure
from surfing.dot8.verify import check_results
from surfing.root_drive import drive
from surfing.tile import trace
from surfing.tile.measure import span


def gated(d):
    """Preserve the source, operand bins, slow period, receiver clocks and entire extracted RC list."""
    slots = [x for x in d["slots"] if x]
    words = [bench.halves(row) for row in slots]
    expected = [value for lo, hi in words for value in (lo, hi, hi, hi, hi)]
    if not expected or d["source"]["words"] != expected:
        raise ValueError("expected two useful fronts followed by three drain fronts per command")
    deck = adapter.patch(d["deck"], adapter.Gate(), meter=False)
    return dict(d, deck=deck, source=dict(d["source"], words=[v for pair in words for v in pair]))


def bind(result, d, t, s, dest, name):
    """Bind the existing DOT8 checks to the exact source, pulse counts and current samples."""
    short = name == "gated"
    edges = {}
    for pins in timing.groups(short).values():
        for pin in pins:
            edges[pin] = audit.events(t, s[pin], pin in audit.INVERSE)
    power = audit.currents(t, s, False)
    if (
        result["deck_sha256"] != sha256(d["deck"].encode()).hexdigest()
        or result["samples"] != len(t)
        or result["source"] != d["source"]
    ):
        raise ValueError("source or sample count mismatch")
    pins = json.dumps(edges, separators=(",", ":")).encode()
    for suffix, data in (("iv", power), ("clocks.json", pins)):
        (dest / f"{name}.{suffix}.gz").write_bytes(gzip.compress(data, mtime=0))
    row = dict(result, iv_sha256=sha256(power).hexdigest(), clock_sha256=sha256(pins).hexdigest())
    return json.loads(json.dumps(row, allow_nan=False))


def hardware(base):
    area = adapter.hardware(adapter.Gate())
    return {
        "original": base,
        "gate": area,
        "cell_area_um2": round(base["cell_area_um2"] + area["net_area_um2"], 4),
        "count": base["count"] + sum(area["added"].values()) - sum(area["removed"].values()),
    }


def compare(folder, cases):
    baseline, trial = cases["original"], cases["gated"]
    for key in (
        "slots",
        "select_ff",
        "temperature_c",
        "corner",
        "supply_v",
        "step_ps",
        "includes_sha256",
        "annotation",
        "ngspice",
        "hardware",
    ):
        if baseline[key] != trial[key]:
            raise ValueError(f"changed comparison field {key}")
    slots = [x for x in baseline["slots"] if x]
    times = [bench.FIRST + i * bench.PERIOD for i, x in enumerate(baseline["slots"]) if x]
    roots = [bench.FIRST + i * bench.PERIOD for i in range(len(baseline["slots"]) + 1)]
    clocks, power = {}, {}
    for name, count in (("original", 5), ("gated", 2)):
        row = cases[name]
        check_results(row, gated=name == "gated")
        stop = row["source"]["stop_ps"]
        pins = gzip.decompress((folder / f"{name}.clocks.json.gz").read_bytes())
        iv = gzip.decompress((folder / f"{name}.iv.gz").read_bytes())
        if (
            row["clock_sha256"] != sha256(pins).hexdigest()
            or row["iv_sha256"] != sha256(iv).hexdigest()
        ):
            raise ValueError("changed clock or current samples")
        e = clocks[name] = json.loads(pins)
        if e.keys() != {pin for group in timing.groups(name == "gated").values() for pin in group}:
            raise ValueError("incomplete pin set")
        for group, signals in timing.groups(name == "gated").items():
            n = count if group in timing.SHORT | {"nand"} else 1 if group == "permit" else 5
            for pin in signals:
                audit.validate_edges(
                    e[pin], [r for r in times for _ in range(n)], group != "permit", pin, stop
                )
        if (
            row["bursts"]["cpu"]["rise_ps"] != roots
            or row["bursts"]["source"]["rise_ps"] != e["clk"]["50"][0]
        ):
            raise ValueError("different clock sequence")
        spent = audit.charge(iv, False, stop, row["step_ps"], roots=roots)
        if (
            spent["supply_energy_pj"] != row["energy"]["supply_energy_pj"]
            or spent["samples"] != row["samples"]
            or spent["slot_pj"]
            != [row["energy"]["before_first_edge_pj"], *row["energy"]["root_intervals_pj"]]
        ):
            raise ValueError("different VDD integral")
        commands = [v for v, slot in zip(spent["slot_pj"][1:-1], row["slots"], strict=True) if slot]
        power[name] = {
            "total_pj": spent["supply_energy_pj"],
            "peak_mw": spent["peak_mw"],
            "mean_mw": spent["mean_mw"],
            "per_command_pj": round(spent["supply_energy_pj"] / len(slots), 6),
            "active_slots_pj": commands,
            "active_mean_mw": round(sum(commands) * 1000 / (len(commands) * bench.PERIOD), 6),
        }
    permit = audit.permit_margins(clocks["gated"]["pin_xsp0_a"], clocks["gated"]["permit"])
    select = [row["bursts"]["select"]["rise_ps"] for row in (baseline, trial)]
    shift = {"select": span([b - a for a, b in zip(*select, strict=True)])}
    skew = {}
    for group, pins in timing.GROUPS.items():
        indices = [i for i in range(5 * len(slots)) if group not in timing.SHORT or i % 5 < 2]
        changes = []
        for pin in pins:
            pre, post = (clocks[key][pin]["50"][0] for key in ("original", "gated"))
            changes.extend(t - pre[i] for t, i in zip(post, indices, strict=True))
        shift[group] = span(changes)
        if group in ("early", "late", "transmit", "launch_latches", "first"):
            skew[group] = {
                k: span([max(x) - min(x) for x in zip(*(e[p]["50"][0] for p in pins), strict=True)])
                for k, e in clocks.items()
            }
    # Comparing only ordered pulse counts would let the gate skip the first
    # front and pass the third instead. Check their phases against the control.
    if any(max(abs(x) for x in bounds) >= 320 for bounds in shift.values()):
        raise ValueError("useful pulse moved by half a clock or more")
    passed = baseline["passed"] and trial["passed"] and min(permit.values()) >= 26
    guards = {
        name: min(slack for bank in row["banks"].values() for slack in bank["slack_ps"].values())
        for name, row in cases.items()
    }
    energy_saved = power["original"]["total_pj"] - power["gated"]["total_pj"]
    return {
        "cases": cases,
        "power": power,
        "gated_hardware": hardware(baseline["hardware"]),
        "permit_margin_ps": permit,
        "skew_ps": skew,
        "rise_change_ps": shift,
        "min_guard_ps": guards,
        "guard_below_step": [name for name, ps in guards.items() if ps < cases[name]["step_ps"]],
        "passed": passed,
        "saved_pj_per_command": round(energy_saved / len(slots), 6) if passed else None,
        "active_saved_percent": round(
            100 * (1 - power["gated"]["active_mean_mw"] / power["original"]["active_mean_mw"]), 4
        )
        if passed
        else None,
        "saved_percent": round(
            100 * (1 - power["gated"]["total_pj"] / power["original"]["total_pj"]), 4
        )
        if passed
        else None,
    }


def verify(folder=adapter.HERE / "cpu"):
    report = json.loads((folder / "comparison.json").read_bytes())
    if compare(folder, report["cases"]) != report:
        raise ValueError("connected comparison differs")
    return report


def run(original, work, output, pattern, simulate, select_ff=DEFAULT_TRIM.select):
    d = bench.circuit(bench.PATTERNS[pattern], trim=Trim(select=select_ff))
    short = gated(d)
    reference = json.loads((original / "results.json").read_bytes())
    if (original / "run.sp").read_text() != d["deck"]:
        raise ValueError("need the matched DOT8 reference")
    if simulate:
        bench.reg.simulate(short, work)
    result = measure.collect(short, work)
    output.mkdir(parents=True, exist_ok=True)
    rows = {}
    for name, data, location, report in (
        ("original", d, original, reference),
        ("gated", short, work, result),
    ):
        if report["samples_sha256"] != trace.payload_sha256(location / "trace.raw"):
            raise ValueError("different raw samples")
        rows[name] = bind(report, data, *drive.samples(data, location), output, name)
    comparison = compare(output, rows)
    (output / "comparison.json").write_text(json.dumps(comparison, indent=2, allow_nan=False) + "\n")
    return comparison


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("original", nargs="?", type=Path)
    p.add_argument("work", nargs="?", type=Path)
    p.add_argument("--output", type=Path)
    p.add_argument("--pattern", choices=bench.PATTERNS, default="cpu")
    p.add_argument("--select-ff", type=float, default=DEFAULT_TRIM.select)
    p.add_argument("--simulate", action="store_true")
    args = p.parse_args()
    if args.original is None and args.work is None and not args.simulate:
        row = verify(args.output or adapter.HERE / "cpu")
    elif args.original and args.work:
        row = run(
            args.original,
            args.work,
            args.output or args.work,
            args.pattern,
            args.simulate,
            args.select_ff,
        )
    else:
        p.error("specify both the original and gated work folders for live runs")
    print(row["power"], row["permit_margin_ps"], row["guard_below_step"])
    return int(not row["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
