"""Intersect the signed Liberty window with the gate model's sampling edge."""
import argparse
from route import CORNERS, MODES, ROOT, dump, read
from limits import MARGIN, physical, window
from screen import digest
from checks import check_constraints


def screen(work, mode, mod, source):
    for name in ("arcs.sdf", "arrivals.tsv", "pulse.rpt", "checks.json"):
        if source["sha256"][name] != digest(work / name):
            raise ValueError(f"{work / name} differs from signed run")
    limits, widths = physical(work, mod)
    period = source["period_ps"]
    result = dict(period_ps=period)
    for percent in (45, 50, 55):
        duty = percent / 100
        key = f"duty_{percent}"
        rows = check_constraints(work, mode, duty, period, digital=True)
        bound = window(rows, widths, duty, limits["internal_floor_ps"])
        original = source[key]
        if (bound["min_period_ps"] < original["min_period_ps"]
                or bound["max_period_ps"] > original["max_period_ps"]
                or bound["feasible"] and not original["feasible"]):
            raise ValueError(f"{work} {key}: digital check widened the signed range")
        result[key] = bound
        if percent == 50:
            dump(work / "digital_checks.json", rows)
            result["checks_sha256"] = digest(work / "digital_checks.json")
            result["setup_slack_ps"] = min(r["setup_slack_ps"] for r in rows)
            result["hold_slack_ps"] = min(r["hold_slack_ps"] for r in rows if r["hold_ps"] is not None)
            if mode.startswith("latch"):
                result["reopen_hold_ps"] = min(r["hold_slack_ps"] for r in rows if r["path"] == "open")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=MODES)
    parser.add_argument("name")
    args = parser.parse_args()
    if not args.name.startswith("csax_") or not args.name.replace("_", "").isalnum():
        parser.error("expected a csax_ trial name")
    build = ROOT / "build/trials" / args.name
    path, = (build / "route").glob("*/storage.json")
    signed = read(path)
    mapped = build / signed["top"] / "mapped.json"
    if (signed["mode"] != args.mode or digest(mapped) != signed["sha256"]["mapped.json"]
            or signed["uncertainty_ps"] != MARGIN):
        parser.error("mode, mapped netlist or uncertainty differs from signed run")
    mod = read(mapped)["modules"][signed["top"]]
    corners = {}
    for corner in CORNERS:
        work = path.parent / "storage" / corner
        row = screen(work, args.mode, mod, signed["corners"][corner])
        corners[corner] = row
        bound = row["duty_50"]
        print(args.mode, corner[:2], bound["min_period_ps"], bound["max_period_ps"],
              bound["setup_pin"], bound["hold_pin"], row["setup_slack_ps"], row["hold_slack_ps"])
    dump(path.with_name("digital.json"), dict(mode=args.mode, storage_sha256=digest(path),
                                             uncertainty_ps=MARGIN, corners=corners))


if __name__ == "__main__":
    main()
