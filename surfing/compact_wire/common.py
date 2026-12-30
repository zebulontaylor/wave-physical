"""Check the same receiver phase on the original and carry-stress bursts."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_wire.run import BUILD, HERE, carry_words
from surfing.extracted.check import reads
from surfing.compact_rc.measure import extrema
from surfing.tile.measure import check_q
from surfing.tile.run import graph
from surfing.tile.trace import edges, payload_sha256, read_raw


def trim_devices(name, deck, run):
    """Check that both control decks change only the final level of buffers."""
    control = "carry700" if name == "trimcarry700" else "split700"
    original = json.loads((HERE/"evidence"/f"{control}.json").read_text())
    if sha256(deck.replace(" sbuf_trim\n", " sbuf\n").encode()).hexdigest() != original["deck_sha256"]:
        raise ValueError(f"unexpected circuit change from {control}")
    models = run["includes_sha256"].copy()
    strong = (BUILD/name/"strong.spice").read_bytes()
    if sha256(strong).hexdigest() != models["strong.spice"]:
        raise ValueError("trimmed buffer model changed")
    models["strong.spice"] = sha256(strong.split(b".subckt sbuf_trim ")[0]).hexdigest()
    if models != original["includes_sha256"]:
        raise ValueError("unrelated model change")
    return [int(i) for i in re.findall(r"^Xg(\d+) .* sbuf_trim$", deck, re.M)]


def read_checks(name, run, delays):
    path = BUILD/name/"trace.raw"
    if payload_sha256(path) != run["samples_sha256"]:
        raise ValueError("samples differ from archived data")
    src, vdd = run["source"], run["supply_v"]
    time, signals = read_raw(path, src["stop_ps"])
    results = [graph.reference("tile", w) for w in src["words"]]
    roots = [src["rise_ps"]+j*src["period_ps"] for j in range(len(results))]
    outputs = [[f"pin_xrx{j}_{side}" for side in ("one", "zero")] for j in range(40)]
    q = [f"q{j}" for j in range(40)]
    traces = {p:edges(time, signals[p], vdd/2) for p in [*q, *(p for pair in outputs for p in pair)]}
    checks = []
    for delay in delays:
        stamps = [r+delay for r in roots]
        trial = reads(time, signals, q, stamps, results, vdd)
        errors = sum(row["bad_bits"] for row in trial)
        if not errors:
            check_q(time, signals, traces, dict(q=q, outputs=outputs), results, stamps, vdd)
        checks.append(dict(delay_ps=delay, bad_bits=errors))
    pairs = ("t1202", "n1202", "pin_xg1216_at", "pin_xg1216_af",
             "pin_xg1217_at", "pin_xg1217_af")
    signals_1202 = {pin:edges(time, signals[pin], vdd/2) for pin in pairs}
    return checks, extrema(time, signals, signals_1202)


def common(trim=False):
    names = ("trim700", "trimcarry700") if trim else ("split700", "carry700")
    runs = []
    bodies = []
    hashes = {}
    changed = {}
    for name in names:
        raw = (HERE/"evidence"/f"{name}.json").read_bytes()
        hashes[name] = sha256(raw).hexdigest()
        run = json.loads(raw)
        deck = (BUILD/name/"run.sp").read_text()
        if sha256(deck.encode()).hexdigest() != run["deck_sha256"]:
            raise ValueError("SPICE source changed")
        if trim:
            changed[name] = trim_devices(name, deck, run)
        bodies.append(re.sub(r"^Vd\d+ .*$", "", deck, flags=re.M))
        runs.append(run)
    baseline, stress = runs
    if (bodies[0] != bodies[1] or baseline["includes_sha256"] != stress["includes_sha256"]
            or stress["source"]["words"] != carry_words()):
        raise ValueError("only D inputs may differ")
    bands = [run["common_q_bands_ps"] for run in runs]
    (left, right), = [(max(a, c), min(b, d)) for a, b in bands[0] for c, d in bands[1]
                      if max(a, c) < min(b, d)]
    # Choose solely from the baseline band before evaluating the stress burst.
    (start, end), = bands[0]
    center = round((start+end)/20)*10
    fixed = stress["carry_read_ps"]
    delays = sorted({t+step for t in (center, fixed) for step in (-20, 0, 20)})
    trials, reset = {}, {}
    for name, run in zip(names, runs, strict=True):
        trials[name], reset[name] = read_checks(name, run, delays)
    guarded = [t for t in sorted({center, fixed}) if left <= t-20 and right >= t+20
               and all(row["bad_bits"] == 0 for checks in trials.values()
                       for row in checks if abs(row["delay_ps"]-t) <= 20)]
    result = dict(hashes=hashes, common_q_band_ps=[left, right], baseline_center_ps=center,
                  fixed_carry_read_ps=fixed, trials=trials, common_guarded_read_ps=guarded)
    if trim:
        result["buffer_1202"] = reset
        result["changed_gates"] = changed
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--trim", action="store_true")
    args = parser.parse_args()
    report = json.dumps(common(args.trim), indent=2)+"\n"
    (BUILD/("common_trim700.json" if args.trim else "common700.json")).write_text(report)
    print(report)
