"""Generate, simulate or remeasure a compiled SKY130 circuit with clocked I/O."""

from argparse import ArgumentParser
import json
from pathlib import Path
import subprocess
import sys

from surfing.compile import emit
from surfing.extracted import run
from . import bench, check


def encode(value):
    return json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n"


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("graph", type=Path)
    p.add_argument("vectors", type=Path)
    p.add_argument("--out", type=Path, required=True, help="fresh simulation directory")
    p.add_argument("--corner", choices=emit.PERIOD_PS, default="tt")
    p.add_argument("--period", type=int, help="clock period in ps")
    p.add_argument("--high-ps", type=int, help="clock high width in ps for fixed settings")
    p.add_argument("--drain", type=int, help="fixed number of extra clocks with a depth-based tail")
    p.add_argument("--phase-ps", type=int, help="signed external data phase in ps for fixed settings")
    p.add_argument("--balance", action="store_true", help="let --auto balance one global data phase")
    p.add_argument("--capture", type=int, help="capture word n on edge n+k (default 2)")
    p.add_argument("--read-after-capture", type=int, help="delay from the selected root edge in ps")
    p.add_argument("--route", type=Path, help="matching routed registered circuit")
    emit.profile_options(p)
    p.add_argument("--holdout", type=Path, help="independent vectors for the frozen automatic setting")
    p.add_argument("--max-trials", type=int, help="maximum training runs in automatic mode")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--auto", action="store_true", help="select one setting for the entire bank")
    mode.add_argument(
        "--stage", action="store_true", help="write the deck and metadata without simulation"
    )
    mode.add_argument("--measure-only", action="store_true", help="verify an existing deck and trace")
    a = p.parse_args()
    g = json.loads(a.graph.read_bytes())
    if a.auto:
        from .schedule import select

        if any(
            v is not None
            for v in (a.capture, a.period, a.read_after_capture, a.phase_ps, a.high_ps, a.drain)
        ):
            p.error("--auto selects the period, high time, phase, capture index, drain and read delay")
        rows = emit.vectors(a.vectors)

        def load_holdout():
            values = emit.vectors(a.holdout)
            if values == rows:
                raise ValueError("use a different input burst for the holdout")
            return values

        count = a.max_trials if a.max_trials is not None else 3
        if count < 1:
            p.error("need at least one training run")
        result = select(
            g,
            rows,
            a.out,
            corner=a.corner,
            route=a.route,
            max_trials=count,
            holdout=load_holdout if a.holdout else None,
            folded=not a.tight,
            weak=a.weak,
            balance=a.balance,
            require_disjoint=a.balance,
        )
        print(result["verdict"].upper(), result["selected"], result["errors"], a.out / "schedule.json")
        return int(not result["passed"])
    if a.holdout or a.max_trials is not None or a.balance:
        p.error("--holdout, --max-trials and --balance require --auto")
    d = bench.design(
        g,
        emit.vectors(a.vectors),
        a.corner,
        period=a.period,
        capture=a.capture if a.capture is not None else 2,
        read_ps=a.read_after_capture,
        phase_ps=a.phase_ps,
        high_ps=a.high_ps,
        drain=a.drain,
        route=a.route,
        folded=not a.tight,
        weak=a.weak,
    )
    schedule = dict(cycles=d["cycles"], useful=d["useful"], read_delay_ps=d["read_delay_ps"])
    meta = encode(dict(emit.metadata(d), **schedule))
    output = a.out / "results.json"
    manifest = a.out / "meta.json"
    if a.measure_only:
        if manifest.exists() and manifest.read_text() != meta:
            raise ValueError("mismatched graph, setting or bench metadata")
    else:
        bench.stage(d, a.out)
        manifest.write_text(meta)
        if a.stage:
            print(d["annotation"]["mode"], a.out / "run.sp")
            return 0
        run.simulate(a.out)
    result = check.measure(d, a.out)
    report = encode(result)
    if a.measure_only and output.exists():
        if encode(json.loads(output.read_bytes())) != report:
            raise ValueError("different measurement from saved report")
    else:
        output.write_text(report)
    print(
        result["verdict"].upper(),
        d["annotation"]["mode"],
        result["read_ps"],
        "ps",
        result["errors"],
        output,
    )
    return int(not result["passed"])


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (
        OSError,
        EOFError,
        KeyError,
        ValueError,
        TypeError,
        RuntimeError,
        subprocess.CalledProcessError,
    ) as exc:
        print("ERROR", exc, file=sys.stderr)
        raise SystemExit(2) from exc
