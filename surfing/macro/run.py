"""Simulate a five- or eight-stage adder directly from its distributed RC extraction."""

import argparse
import os
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from surfing import sweep
from surfing.arithmetic import add2
from surfing.macro import extract
from surfing.macro.route import Adder, BUILD, HERE, LINKS, SURF, WN
from surfing.tile.shared import stage
from surfing.tile.trace import payload_sha256, read_raw

DEST = BUILD / "long"
PVT = {"tt": (680, 5), "ff": (430, 3), "ss": (2040, 14)}
EIGHT = {"tt": (915, 7), "ff": (608, 4), "ss": (2760, 18)}


def settings(corner, name=None, period=None, words=None, step=None, eight=False):
    interval, resolution = (EIGHT if eight else PVT)[corner]
    name = ("eight_" if eight else "") + (name or corner)
    return dict(corner=corner, name=name, period=period or interval,
                delay=0, width=0, words=words or add2.WORDS, links=5 if eight else LINKS,
                tap_options={"wn": WN}, boundary=True, shared=True, step=step or resolution)


def circuit(macro, body, names, assisted=True, shift_mv=0):
    """Apply threshold stress to the transmitters or ground the logic assist gates."""
    monitor = {"vdd": set(), "vss": set(), "dynamic": set(), "loads": {}}
    output, tx, assists = [], 0, 0
    for line in body.splitlines():
        if line.startswith("M"):
            p = line.split()
            terminals = p[1:5]
            roots = [extract.root(n) for n in terminals]
            if any(names[n].startswith("xtx") for n in roots):
                tx += 1
                if shift_mv:
                    sign = -1 if "__pfet_" in line else 1
                    p.append(f"delvto={sign*shift_mv}m")
            if re.fullmatch("f[1-9][0-9]*", roots[1]):
                assists += 1
                if not assisted:
                    p[2] = "0"
            for pin, root in zip(terminals, roots, strict=True):
                if root in ("vdd", "vss"):
                    monitor[root].add(pin)
                if names[root].endswith(("_gt", "_gf", "_pre")):
                    monitor["dynamic"].add(pin)
            if roots[1] in macro.terminals and p[2] != "0":
                monitor["loads"][p[2]] = roots[1]
            line = " ".join(p)
        output.append(line)
    logic_gates = sum("fast" in pins for _, pins, _ in macro.instances.values())
    if tx != 72 or assists != 4*logic_gates:
        raise ValueError("Unexpected TX or assist device count")
    return output, monitor


def netlist(macro, body, names, args, **controls):
    source, stop = add2.deck(**args)
    circuit_lines, monitor = circuit(macro, body, names, **controls)
    lines = []
    # Keep only the supplies, external sources, model cards and Q loads.
    for line in source.splitlines():
        if line.endswith('/models.spice"'):
            lines.extend([line, *circuit_lines])
        elif line == ".control":
            if "q3" in macro.terminals:
                lines.append("Cq3 q3 0 6f")
            break
        elif line.startswith("Cq") or not line.startswith((".include", "X", "C", ".save")):
            lines.append(line)
    probes = set(macro.terminals).union(*monitor.values())
    vectors = ["i(vdd)"] + [f"v({node})" for node in sorted(probes)]
    for i in range(0, len(vectors), 20):
        lines.append(".save "+" ".join(vectors[i:i+20]))
    step = args["step"]
    lines.extend([".control", "set num_threads=1", ".endc",
                  f".tran {step}p {stop}p 0 {step}p", ".end", ""])
    return "\n".join(lines), stop, monitor


def simulate(args, net, folder=DEST, saved=False):
    text, stop, _ = net
    name = args["name"]
    source = folder/(name+".sp")
    log = folder/(name+".log")
    raw = folder/(name+".raw")
    if not saved:
        stage(folder/args["corner"], args["corner"])
        source.write_text(text)
        raw.unlink(missing_ok=True)
        with log.open("w") as out:
            subprocess.run(["ngspice", "-n", "-b", "-r", raw.name, source.name],
                           cwd=folder, check=True, stdout=out, stderr=out,
                           env={**os.environ, "OMP_NUM_THREADS": "1", "OMP_THREAD_LIMIT": "1",
                                "OPENBLAS_NUM_THREADS": "1"})
    if source.read_text() != text:
        raise ValueError(f"Stale deck {source}")
    diagnostics = log.read_text().lower()
    if "no. of data rows" not in diagnostics or any(s in diagnostics for s in ("warning", "error", "abort")):
        raise ValueError(f"Check {log}")
    return read_raw(raw, stop)


def trials(eight=False):
    for corner in PVT:
        yield settings(corner, eight=eight), dict(assisted=True, shift_mv=0)
    for assisted in (True, False):
        for delta in (-50, 50):
            key = ("on" if assisted else "off")+("_early" if delta < 0 else "_late")
            yield (settings("tt", name=key, words=[7]*4, step=6 if eight else 4, eight=eight),
                   dict(assisted=assisted, shift_mv=delta))


def contrast(early, late, relative=False):
    """Compare corresponding rises, optionally removing shifts in the local timing tap."""
    if early["source"] != late["source"] or early["pins"] != late["pins"]:
        raise ValueError("Stimuli differ")

    def delta(pins):
        left, right = [add2.events(trace, pins) for trace in (early, late)]
        if ([row[2] for row in left] != [row[2] for row in right]
                or len(left) != len(early["source"]["words"])):
            raise ValueError(f"Unmatched pulses on {pins}")
        return [b[0]-a[0] for a, b in zip(left, right, strict=True)]

    rows = [add2.INPUTS]+[[cell[0] for cell in row] for row in add2.stages(early["deck_args"]["links"])]
    result = []
    for tap, names in zip(early["pins"]["taps"], rows, strict=True):
        shifts = delta([tap])
        peak = max(abs(d-(s if relative else 0)) for name in names
                   for d, s in zip(delta(add2.rails(name)), shifts, strict=True))
        result.append(round(peak, 4))
    return result


def trial(macro, body, names, args, controls, saved=False, folder=DEST, validator=None):
    from surfing.macro.measure import evaluate
    net = netlist(macro, body, names, args, **controls)
    time, voltage = simulate(args, net, folder, saved)
    row, trace = evaluate(macro, args, net, time, voltage, validator)
    name = args["name"]
    trace["controls"] = controls
    target = folder/"traces"/(name+".json")
    add2.write_json(target, trace)
    row.update(**controls, trace_sha256=extract.build.digest(target),
               samples_sha256=payload_sha256(folder/(name+".raw")),
               models_sha256=extract.build.digest(folder/args["corner"]/"models.spice"))
    add2.write_json(folder/(name+".json"), row)
    print(name, row.get("reason", "pass"), flush=True)
    return row, trace


def sources():
    paths = ("macro/route.py", "macro/extract.py", "macro/run.py", "macro/measure.py",
             "layout/build.py", "layout/cells.py", "layout/support.py", "layout/deck.py",
             "layout/compare.py", "layout/setup.sh", *add2.DEPENDENCIES)
    return {key: extract.build.digest(SURF/key) for key in paths}


def evidence(report, runs, traces):
    magic = extract.build
    versions = {
        "magic": subprocess.check_output([magic.MAGIC, "--version"], text=True).strip(),
        "klayout": subprocess.check_output(["klayout", "-v"], text=True).strip(),
        "ngspice": next(row.split()[1] for row in subprocess.check_output(
            ["ngspice", "-v"], text=True).splitlines() if "ngspice-" in row),
    }
    tech = [*sorted(magic.TECH.parent.glob("sky130A*.tech")), magic.TECH.parent/"sky130.lydrc"]
    stress, relative = {}, {}
    good = {row["name"] for row in runs if row["passed"]}
    prefix = "eight_" if any(name.startswith("eight_") for name in good) else ""
    for key in ("on", "off"):
        early, late = prefix+key+"_early", prefix+key+"_late"
        if {early, late} <= good:
            stress[key] = contrast(traces[early], traces[late])
            relative[key] = contrast(traces[early], traces[late], relative=True)
    return dict(versions=versions, model_revision=sweep.REV, sources_sha256=sources(),
                rules_sha256={path.name: magic.digest(path) for path in tech},
                geometry=report, runs=runs, stage_spread_ps=stress,
                stage_relative_spread_ps=relative)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=[a["name"] for a, _ in trials()]+["smoke"],
                        action="append", help="run only these cases")
    parser.add_argument("--eight", action="store_true", help="add three relay stages")
    parser.add_argument("--reuse-layout", action="store_true", help="reuse existing Magic extractions")
    parser.add_argument("--remeasure", action="store_true", help="check existing decks and waveforms")
    options = parser.parse_args()
    sweep.fetch_models()
    folder = BUILD/"eight" if options.eight else DEST
    macro = Adder(links=5 if options.eight else LINKS)
    body, report, names = extract.geometry(macro, folder, options.remeasure or options.reuse_layout)
    selected = list(trials(options.eight))
    if options.case:
        selected = [(a, c) for a, c in selected if a["name"].removeprefix("eight_") in options.case]
        if "smoke" in options.case:
            selected.append((settings("tt", name="smoke", words=add2.WORDS[:4], eight=options.eight),
                             dict(assisted=True, shift_mv=0)))
    runs, traces = [], {}
    for args, controls in selected:
        row, trace = trial(macro, body, names, args, controls, options.remeasure, folder)
        runs.append(row)
        traces[row["name"]] = trace
    output = folder/("selected.json" if options.case else "results.json")
    add2.write_json(output, evidence(report, runs, traces))
    print(output)
    return int(not all(row["passed"] for row in runs))


if __name__ == "__main__":
    raise SystemExit(main())
