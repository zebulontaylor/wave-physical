"""Test receiver time-step sensitivity on the first ten recorded output pairs."""

import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.readout import connected, replay
from surfing.reference import hd
from surfing.tile import run, trace


def models(report):
    return {
        name: report["includes_sha256"][name]
        for name in ("and.spice", "hd.spice", "io.spice", "models.spice")
    }


def make_source(report, events):
    d = connected.circuit("tail3_w095")
    if report["deck_sha256"] != replay.digest(d["deck"].encode()):
        raise ValueError("changed full tile")
    pins = {key: d["pins"][key][:10] for key in ("outputs", "q")}
    return dict(report, pins=pins, edges=events["half"])


def design(source, stream):
    inputs = replay.check_source(stream, source, bits=10)
    full = connected.circuit("tail3_w095")
    # Reuse the exact nine-pulse root and the same three shared drivers.
    clock = full["deck"].split("Vclk ", 1)[1].split("Vclear", 1)[0]
    if clock.count("PWL") != 1 or not clock.rstrip().endswith(")"):
        raise ValueError("unexpected clock source")
    lines = replay.rail_sources(stream) + ["Vclk " + clock, ".save v(clear) v(clk)"]
    for i, (one, zero) in enumerate(stream["outputs"]):
        lines.extend(
            [f"Xrx{i} {one} {zero} clear q{i} vdd surf_rx", f"Cq{i} q{i} 0 6f", f".save v(q{i})"]
        )
    local, clocks, q = connected.two_groups(dots=1)
    stop = stream["source"]["stop_ps"]
    lines.extend(local)
    lines.extend(
        [
            ".control",
            "set num_threads=1",
            f"tran 1p {stop}p 0 1p",
            "write trace.raw all",
            "quit",
            ".endc",
            ".end",
            "",
        ]
    )
    return dict(
        source=stream["source"],
        pins=source["pins"],
        capture_clocks=clocks,
        capture_q=q,
        inputs=inputs,
        deck="\n".join(lines),
    )


def verify(report, events, row):
    d = design(make_source(report, events), row["stream"])
    if (
        row["deck_sha256"] != replay.digest(d["deck"].encode())
        or row["includes_sha256"] != models(report)
        or row["inputs"] != d["inputs"]
        or row["step_ps"] != 1
    ):
        raise ValueError("wrong fine-step stimulus")
    output = connected.read_bank(d, row["pins"], bits=10)
    if output != row["output"]:
        raise ValueError("different receiver timing")
    return output


def collect(work, dest, simulate):
    report = json.loads((work / "results.json").read_bytes())
    events = json.loads((work / "pins.json").read_bytes())
    source = make_source(report, events)
    stream = replay.extract(work, source)
    d = design(source, stream)
    if simulate:
        dest.mkdir(parents=True)
        hd.stage(dest, "tt")
        (dest / "io.spice").write_bytes((run.SURF / "io/io.spice").read_bytes())
        (dest / "run.sp").write_text(d["deck"])
        run.simulate(dest)
    log = (dest / "run.log").read_text()
    if any(word in log.lower() for word in ("warning", "error", "aborted")):
        raise ValueError(f"see {dest}/run.log for ngspice diagnostics")
    (version,) = re.findall(r"^(ngspice-\S+) done$", log, re.M)
    includes = {p.name: hd.digest(p) for p in sorted(dest.glob("*.spice"))}
    if (dest / "run.sp").read_text() != d["deck"] or includes != models(report):
        raise ValueError("different receiver models or deck")
    path = dest / "trace.raw"
    t, s = trace.read_raw(path, d["source"]["stop_ps"])
    evidence = connected.observations(d, t, s)
    result = dict(
        step_ps=1,
        ngspice=version,
        includes_sha256=includes,
        stream=stream,
        inputs=d["inputs"],
        deck_sha256=hd.digest(dest / "run.sp"),
        samples_sha256=trace.payload_sha256(path),
        pins=evidence,
        output=connected.read_bank(d, evidence, bits=10),
    )
    output = verify(report, events, result)
    (dest / "results.json").write_text(json.dumps(result, separators=(",", ":"), allow_nan=False) + "\n")
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, help="completed tail3_w095 output directory")
    parser.add_argument("dest", type=Path)
    parser.add_argument(
        "--simulate", action="store_true", help="run the ten-bit bank in a new directory"
    )
    args = parser.parse_args()
    result = collect(args.work, args.dest, args.simulate)
    print(result["margin_ps"])
    raise SystemExit(int(not result["passed"]))
