"""Use GasP in the connected TT dot product and 2×2 tile."""

import argparse
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.gasp.chain import chain
from surfing.tile import run, trace
from surfing.gasp.run import timing
from surfing.arithmetic.add2 import write_json
from surfing.review import corners, phase

BUILD = run.BUILD.parent / "gasp"


def design(name, *, corner="tt", assist=True):
    # The clocked generator's inverter width and short first tap apply only
    # to that generator. All GasP taps use the same devices.
    def backbone(depth, *, prefix, short, wn=None):
        return chain(depth, prefix=prefix, reset="clear")

    revision = "v1b" if name == "tile" else "v1"
    d = run.variant(name, revision, corner=corner, assist=assist, spine_builder=backbone)
    d["wn"] = None
    d["libs"] = ["gasp/gasp.spice" if p == "pulses/chain.spice" else p for p in d["libs"]]
    d["deck"] = d["deck"].replace('.include "chain.spice"', '.include "gasp.spice"')
    if name == "tile":
        states = [f".save v(b{k}_p{j})" for k, taps in enumerate(d["pins"]["spines"])
                  for j in range(len(taps)+1)]
        d["deck"] = d["deck"].replace(".control", "\n".join(states) + "\n.control")
    return d


def check_handshakes(d, dest):
    """Check the inject, state, tap and drain waveforms on every timing chain."""
    times, signals = trace.read_raw(dest / "trace.raw", d["source"]["stop_ps"])
    checks = []
    for k, taps in enumerate(d["pins"]["spines"]):
        names = {f"f{j}": tap for j, tap in enumerate(taps)}
        names.update({f"fp{j}": f"b{k}_p{j}" for j in range(len(taps)+1)})
        names["clk"] = "clk"
        edges = {p: trace.edges(times, signals[node], d["supply_v"]/2) for p, node in names.items()}
        report = dict(edges=edges, source=d["source"], deck_args=dict(corner=d["corner"]),
                      pins=dict(taps=[f"f{j}" for j in range(len(taps))]))
        check = timing(report, times, {p: signals[node] for p, node in names.items()})
        check["links"] = {names[p]: edges[p] for p in names if p.startswith("fp")}
        checks.append(check)
    return checks


def simulate(name, saved=False):
    dest = BUILD / name
    d = design(name)
    report, failure = dest / "results.json", dest / "failure.json"
    if not saved:
        run.stage_deck(d, dest)
        report.unlink(missing_ok=True)
        failure.unlink(missing_ok=True)
        run.simulate(dest)
    includes = phase.check_includes(dest, d)
    try:
        result = run.measure(d, dest)
    except run.Reject as err:
        if name == "tile":
            err.report["handshake"] = check_handshakes(d, dest)
        write_json(failure, err.report)
        raise SystemExit(f"FAIL {name}, {err}. {failure}") from err
    result["includes_sha256"] = dict(sorted(includes.items()))
    if name == "tile":
        result["handshake"] = check_handshakes(d, dest)
    write_json(report, result)
    measurement = corners.observe(dest, result)
    measurement["phase"] = corners.compare(measurement, result)
    write_json(dest / "phase.json", measurement)
    print(report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=("dot4", "tile"))
    parser.add_argument("--saved", action="store_true", help="recheck an existing transient")
    args = parser.parse_args()
    simulate(args.name, args.saved)
