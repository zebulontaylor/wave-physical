"""Check higher tile launch rates using matching clock and transmitter measurements."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE.parents[2] / "wave-eda")]
from surfing.native import replay
from surfing.native.__main__ import Experiment
from surfing.native.archive import summarize
from surfing.native.transitions import transition
from surfing.operating import schedule
from surfing.optimized.rates import READS, dump, read_points
from optimized import build


def run(corner, period, *, capture):
    path = HERE / "rates" / f"{corner}{period}"
    if capture:
        src = HERE.parents[1] / f"build/surfing/optimized-screen-{corner}-{period}"
        path.mkdir(parents=True, exist_ok=True)
        for name in ("timing.json", "tx4.json"):
            (path / name).write_bytes((src / name).read_bytes())
    graph = build("tile", "fanout")
    cells = json.loads((HERE.parent / "fitted" / f"{corner}.json").read_bytes())
    cycles, shift = READS[corner, period]
    case = Experiment(graph, cells, path / "timing.json", profile="fanout/1.15",
                      tx=path / "tx4.json", cycles=cycles, phase=shift)
    if case.chain["period_ps"] != period or case.source["tx_period_ps"] != period:
        raise ValueError("clock and transmitter periods must match")
    result = summarize(case.run(10240))
    stream = transition().burst("tile")
    coverage = transition().summarize(graph, stream)
    if coverage["incomplete_cells"]:
        raise ValueError("missing adjacent input pair")
    timing, inputs, rx = schedule(graph, case.chain, case.io, stream,
                                  capture_cycles=cycles, phase_ps=shift)
    pairs = summarize(replay(graph, cells, timing, inputs, receiver=rx))
    controls = []
    for c, s in read_points(cycles, shift, period):
        if (c, s) == (cycles, shift):
            continue
        case.cycles, case.phase = c, s
        trial = summarize(case.run(10240))
        controls.append({k: trial[k] for k in ("capture_cycles", "capture_shift_ps", "passed",
                                               "good", "errors", "margins_ps", "observed_sha256")})
        if s:
            later = dict(rx, capture_ps=rx["capture_ps"] + s - shift)
            crossing = summarize(replay(graph, cells, timing, inputs, receiver=later))
            controls[-1]["adjacent_pairs"] = {k: crossing[k] for k in ("passed", "good", "margins_ps")}
    report = dict(random_and_directed=result, adjacent_pairs=pairs,
                  coverage=coverage, other_reads=controls)
    output = path / "replay.json"
    if capture:
        dump(output, report)
    elif json.loads(output.read_bytes()) != report:
        raise ValueError(f"replay differs from {output}")
    print(output.name, sha256(output.read_bytes()).hexdigest())
    recovery_control = (corner, period) == ("tt", 450)
    if (result["passed"] == recovery_control or not pairs["passed"] or
            recovery_control and result["errors"]["recovery"] == 0):
        raise SystemExit("failed primary pulse checks")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", action="store_true")
    args = parser.parse_args()
    for point in READS:
        run(*point, capture=args.capture)
