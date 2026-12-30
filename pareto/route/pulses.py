"""Verify each nominal pulse floor against propagated duty distortion at its worst sink."""

import argparse
import csv
from decimal import Decimal
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from pareto.route.paths import HERE, ROOT
from pulse import check_pulses
from screen import CORNERS, PREFIX, check_annotation, digest, run
from trial import read, verify_hashes


def measure(data, corner):
    trial, top = data["trial"], data["top"]
    route = ROOT / "build/trials" / trial / "route" / top
    work = ROOT / "build/pareto/route" / trial / corner / "pulse"
    work.mkdir(parents=True, exist_ok=True)
    lib = Path(os.environ["SKY130HD"]).resolve() / (PREFIX + corner + ".lib")
    files = [route / f for f in ("routed.v", "routed.spef", "summary.json")]
    verify_hashes([lib, *files], data["sha256"])
    run(["sta", "-threads", "1", "-no_init", "-exit", str(HERE / "pulses.tcl")],
        work, "sta.log", TOP=top, LIB=str(lib), NETLIST=str(route / "routed.v"),
        PARASITICS=str(route / "routed.spef"))
    if "Warning:" in (work / "sta.log").read_text():
        raise ValueError(f"inspect {work / 'sta.log'}")
    check_annotation(work / "parasitics.rpt")
    with (work / "edges.tsv").open() as f:
        pins = {row.pop("pin"): row for row in csv.DictReader(f, delimiter="\t")}
    if len(pins) != data["clock_sinks"]:
        raise ValueError("clock pin coverage differs from trial")
    row = check_pulses(work / "pulse.rpt", set(pins), data["uncertainty_ps"])
    if read(route / "summary.json")["corners"][corner]["pulse"] != row:
        raise ValueError(f"{work}: pulse checks changed")
    pin = row["limiting_pin"]
    edges = {key: Decimal(val) * 1000 for key, val in pins[pin].items()}
    lost = Decimal(5000) - Decimal(str(row["actual_ps"]))
    shift = edges["rise_ns"] + 5000 - edges["fall_ns"]
    if row["polarity"] == "low":
        shift = -shift
    if abs(lost - shift) > Decimal("0.05"):
        raise ValueError(f"{work}: edge difference and pulse shrinkage disagree")
    return dict(trial=trial, corner=corner, pin=pin, polarity=row["polarity"],
                rise_slew_ps=edges["rise_slew_ns"], fall_slew_ps=edges["fall_slew_ns"],
                required_ps=row["required_ps"], lost_width_ps=lost, uncertainty_ps=data["uncertainty_ps"],
                period_floor_ps=row["min_period_ps"], summary_sha256=digest(route / "summary.json"))


def save(output, rows):
    with output.open("w") as f:
        writer = csv.DictWriter(f, list(rows[0]), delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(output, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    available = {p.stem: p for p in HERE.glob("*.json")}
    parser.add_argument("trials", nargs="*")
    parser.add_argument("--collect", action="store_true",
                        help="combine all archived trials' measured TSVs without re-running STA")
    args = parser.parse_args()
    if (args.collect and args.trials) or set(args.trials) - available.keys():
        parser.error("give archived trial names or --collect alone")
    combined = []
    for trial in args.trials or sorted(available):
        archive = read(available[trial])
        output = ROOT / "build/pareto/route" / trial / "pulses.tsv"
        if args.collect:
            with output.open() as f:
                rows = list(csv.DictReader(f, delimiter="\t"))
            if (tuple(row["corner"] for row in rows) != CORNERS or
                    any(row["trial"] != trial or row["summary_sha256"] != archive["sha256"]["summary.json"]
                        for row in rows)):
                raise ValueError(f"unmatched pulse table at {output}")
            combined.extend(rows)
        else:
            save(output, [measure(archive, c) for c in CORNERS])
    if args.collect:
        save(ROOT / "build/pareto/route/pulses.tsv", combined)
