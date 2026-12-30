"""Exercise the lean dual-rail library in the connected fused arithmetic graph."""

import argparse
from collections import Counter
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from surfing.lean import family
from surfing.lean.diagnose import analyze
from surfing.compact import design
from surfing.optimized import run as fused
from surfing.tile import measure, run
from surfing.tile.trace import read_raw


def circuit(kind, period, corner="tt"):
    if kind == "tail3_h240":
        from surfing.lean.duty import widen
        return widen(circuit("tail3", period, corner),240)
    if kind == "tail3_w095":
        from surfing.trim.chain import apply_trim
        return apply_trim(circuit("tail3", period, corner), "w0.95")
    if kind == "tail3":
        from surfing.lean import relays
        return relays.circuit(period, corner)
    if kind == "dot4":
        return fused.circuit("dot4", "fused", corner, period=period, taper=True,
                             keeper=True, wn=1.15)
    if kind.startswith("dot4_"):
        return design.circuit(kind[5:], period, corner, name="dot4")
    return design.circuit(kind, period, corner)


def files(d, profile):
    include = {Path(p).name: (family.SURF/p).read_text() for p in d["libs"]}
    return include | family.cells(**family.PROFILES[profile]) | {"run.sp": d["deck"]}


def simulate(d, profile, folder, saved):
    run.sweep.fetch_models()
    expected = files(d, profile)
    folder.mkdir(parents=True, exist_ok=True)
    if saved:
        with TemporaryDirectory(dir=folder) as temp:
            run.stage(Path(temp), d["corner"])
            expected.update({p.name:p.read_text() for p in Path(temp).glob("*.spice")})
        if any((folder/k).read_text() != s for k, s in expected.items()):
            raise ValueError(f"Stale deck in {folder}")
        text = (folder/"run.log").read_text().lower()
        if any(s in text for s in ("warning", "error", "abort")) or "binary raw file" not in text:
            raise ValueError(f"Check {folder}/run.log")
    else:
        run.stage(folder, d["corner"])
        for key, text in expected.items():
            (folder/key).write_text(text)
        run.simulate(folder)


def inventory(text):
    clocks = Counter()
    logic = Counter()
    wires = Counter()
    pads = []
    for line in text.splitlines():
        if line.startswith("X"):
            parts = line.split()
            typ = parts[-2] if "=" in parts[-1] else parts[-1]
            if typ in ("surf_tap", "inv"):
                clocks[typ+" "+parts[-1]] += 1
            else:
                logic[typ] += 1
        elif line.startswith("Cpad"):
            pads.append(float(line.split()[-1].removesuffix("f")))
        elif line.startswith(("R","C")):
            wires[line[0]] += 1
    return dict(clock_cells=clocks, data_cells=logic, other_passives=wires,
                pads=len(pads), pad_ff=round(sum(pads), 5))


def evaluate(kind, period, profile, folder, saved=False, corner="tt", cycles=3, offset=None, shift=0):
    d = circuit(kind, period, corner)
    if offset is not None:
        d = design.drive(d, offset)
    simulate(d, profile, folder, saved)
    return measure_design(d, kind, profile, folder, cycles, shift)


def measure_design(d, kind, profile, folder, cycles=3, shift=0):
    """Measure a completed deck, using the caller's design for shifted corners."""
    period = d["source"]["period_ps"]
    offset = d.get("data_offset_ps")
    r = None
    try:
        r = measure.measure(d, folder, check_storage=False)
        time, volts = read_raw(folder/"trace.raw", d["source"]["stop_ps"])
        stamps = [t+cycles*period+shift for t in r["edges"]["clk"]["rise_ps"]]
        if stamps[0] <= 0 or stamps[-1] >= time[-1]:
            raise ValueError("Insufficient receiver drain time")
        expected = [row["word"] for row in r["outputs"]]
        r["q"] = measure.check_q(time, volts, r["edges"], d["pins"], expected, stamps,
                                 d["supply_v"])
        windows = [q["stable_ps"] for q in r["q"]]
        r["guard_ps"] = [round(min(t-a for (a, _), t in zip(windows, stamps, strict=True)), 3),
                         round(min(b-t for (_, b), t in zip(windows, stamps, strict=True)), 3)]
        if min(r["guard_ps"]) < 20:
            raise measure.Reject("guard", "less than 20 ps storage guard")
        r["passed"] = True
    except measure.Reject as err:
        if r is None:
            r = err.report
        r.update(passed=False, failure=err.failure)
    r.update(variant=kind, profile=profile, settings=family.PROFILES[profile],
             graph_sha256=fused.graph_hash(d["graph"]), read_cycles=cycles, read_shift_ps=shift, data_offset_ps=offset,
             inventory=inventory(d["deck"]))
    settings = family.PROFILES[profile]
    nominal = family.PROFILES[settings.get("drawn", profile)]
    analyze(d, r, folder, cycles, nominal.get("short", False), shift)
    return r


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("kind")
    p.add_argument("profile", choices=family.PROFILES)
    p.add_argument("period", type=int)
    p.add_argument("--cycles", type=int, default=3)
    p.add_argument("--shift", type=int, default=0, help="read shift relative to the capture root in ps")
    p.add_argument("--offset", type=int, help="center data changes this many ps after the root")
    p.add_argument("--corner", choices=run.CORNERS, default="tt")
    p.add_argument("--work", type=Path)
    p.add_argument("--remeasure", action="store_true")
    args = p.parse_args()
    stem = f"{args.kind}_{args.profile}_{args.corner}_{args.period}"
    if args.offset is not None:
        stem += f"_d{args.offset}"
    folder = args.work or family.BUILD/stem
    row = evaluate(args.kind, args.period, args.profile, folder, args.remeasure,
                   args.corner, args.cycles, args.offset, args.shift)
    output = folder/"results.json"
    output.write_text(json.dumps(row, indent=2, allow_nan=False)+"\n")
    print(output, "accepted", row["accepted"], "launch guard", row["launch_guard_passed"],
          row.get("failure", row.get("guard_ps")))
    return int(not row["accepted"])


if __name__ == "__main__":
    raise SystemExit(main())
