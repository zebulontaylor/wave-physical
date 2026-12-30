"""Archive and verify direct compile_io runs on one extracted syndrome route."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory

from surfing.fec import report
from surfing.fec.streams import digest, read, require
from surfing.routed_pvt.run import hardware
from surfing.tile.trace import payload_sha256

HERE = Path(__file__).resolve().parent
TOP = "fec4_wave"
CORNERS = ("ff", "ss")


def verify(folder, corner):
    """Check timing, input provenance and all available capture and pulse witnesses."""
    plan = read(folder / "schedule.json")
    require(corner in CORNERS and 1 <= len(plan["trials"]) <= 3, "wrong corner or trial count")
    require(bool(plan["selected"]) == bool(plan["holdout"]), "missing or premature holdout")
    result = report.compare(folder, corner)
    require(result["route"] == TOP and result["coupled"], "expected coupled fec4_wave")
    tt = read(report.CASES / "estimated4" / "trial-0" / "results.json")
    require(result["design"] == read(report.CASES / "estimated4" / "design.json"),
            "changed registered boundary")
    # The same extracted Weak custom masters use corner-specific MOS models.
    models = read(HERE.parents[1] / "registered_pvt" / "models.json")[corner]
    del models["tight.spice"]
    models["weak.spice"] = tt["includes_sha256"]["weak.spice"]
    for name in result["trials"]:
        row = read(folder / name / "results.json")
        require(row["annotation"]["spef_sha256"] == result["spef_sha256"]
                and row["includes_sha256"] == models, "different extraction or corner models")
    return dict(result, hardware=read(folder / "hardware.json"))


def archive(run, dest, corner):
    graph, _ = report.source(TOP)
    plan = read(run / "schedule.json")
    cards = []
    for trial in [*plan["trials"], plan["holdout"]]:
        if not trial:
            continue
        work = run / trial["path"]
        row = read(work / "results.json")
        require(payload_sha256(work / "trace.raw") == trial["samples_sha256"],
                "different simulation samples")
        require({p.name: digest(p) for p in work.glob("*.spice")} == row["includes_sha256"],
                "different model files")
        cards.append(hardware((work / "run.sp").read_text()))
    require(cards and all(c == cards[0] for c in cards), "changed circuit between trials")
    dest.mkdir()
    report.write(dest / "design.json", read(report.CASES / "estimated4" / "design.json"))
    report.archive_trials(run, dest, graph)
    report.write(dest / "hardware.json", cards[0])
    return verify(dest, corner)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("corner", choices=CORNERS)
    parser.add_argument("--run", type=Path, help="remeasure activity from a compile_io output")
    parser.add_argument("--save", type=Path, help="save a fresh evidence directory")
    args = parser.parse_args()
    if args.save and not args.run:
        parser.error("--save requires --run")
    if args.save:
        result = archive(args.run, args.save, args.corner)
    else:
        result = verify(HERE / args.corner, args.corner)
        if args.run:
            with TemporaryDirectory() as tmp:
                actual = archive(args.run, Path(tmp) / "evidence", args.corner)
                require(actual == result, "replay differs from archived trials")
    print(args.corner, "verified holdout" if result["verified"] else "rejected", result["selected"])
    for name, trial in result["trials"].items():
        print(name, trial["period_ps"], trial["phase_ps"], trial["errors"])


if __name__ == "__main__":
    main()
