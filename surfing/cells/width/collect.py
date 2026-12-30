"""Read every ngspice transient, retaining any failed pulses and storage checks."""

import csv
from hashlib import sha256
import json

from measure import measure
from run import BUILD, CASES, CORNERS, HERE, MODES, OUTPUTS, SKEW_PS, sweep
from tile.trace import payload_sha256

FILES = ("fixture.py", "run.py", "measure.py", "collect.py", "width.spice", "../dual.spice",
         "../../and.spice", "../../io/io.spice", "../characterize.py", "../../sweep.py",
         "../../tile/shared.py", "../../tile/trace.py", "../../layout/deck.py",
         "../../layout/rails.spice", "../../layout/support.spice", "../../drive/wsbuf.spice",
         "../../drive/wsxor.spice", "../../layout/sense2.spice")
COLUMNS = ("case", "mode", "gate", "launch", "bit", "rise_ps", "width_ps", "overlap_ps",
           "peak", "quiet", "recovery_ps", "ready_ps", "stored", "errors")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def summary(rows):
    checks = [r for r in rows if r["gate"] in OUTPUTS]
    pulse = [r for r in rows if set(r["errors"]) - {"reset", "storage"}]
    return dict(events=len(rows), failed_events=sum(bool(r["errors"]) for r in rows),
                pulse_errors=len(pulse), reset_warnings=sum("reset" in r["errors"] for r in rows),
                reads=len(checks), wrong_reads=[[r["gate"], r["launch"]] for r in checks
                                               if r["stored"] != r["bit"]],
                peak_min=min(r["peak"] for r in rows), quiet_max=max(r["quiet"] for r in rows),
                ready_min_ps=min(r["ready_ps"] for r in rows),
                majority_overlap_ps=[r["overlap_ps"] for r in rows
                                     if r["gate"] == 1649 and r["launch"] in (1, 3, 6)])


def compare(before, after, selected):
    """Compare the same gate and launch only for streams with no failed events."""
    if any(r["errors"] for r in before + after):
        raise ValueError("cannot infer delay shifts from failed events")
    changed, unchanged = [], []
    for a, b in zip(before, after, strict=True):
        if any(a[k] != b[k] for k in ("gate", "launch", "bit")):
            raise ValueError("misaligned control")
        (changed if a["gate"] in selected else unchanged).append((a, b))
    ratios = [(b["width_ps"]-a["width_ps"])/a["width_ps"] for a, b in changed]
    if min(ratios) <= 0:
        raise ValueError("pulse shortening in a widened gate")
    cost = [(b["recovery_ps"]-a["recovery_ps"])/(b["width_ps"]-a["width_ps"])
            for a, b in changed]
    return dict(width_gain_min_pct=round(100*min(ratios), 4),
                width_gain_max_pct=round(100*max(ratios), 4),
                added_recovery_per_added_high_max=round(max(cost), 5),
                rise_shift_max_ps=round(max(abs(b["rise_ps"]-a["rise_ps"])
                                            for a, b in changed), 3),
                other_rise_shift_max_ps=round(max(abs(b["rise_ps"]-a["rise_ps"])
                                                  for a, b in unchanged), 3),
                other_recovery_increase_max_ps=round(max(b["recovery_ps"]-a["recovery_ps"]
                                                         for a, b in unchanged), 3))


def collect():
    fixture = BUILD/"fixture.json"
    data = json.loads(fixture.read_text())
    report = dict(model_revision=sweep.REV, source_sha256={f: digest(HERE/f) for f in FILES},
                  fixture_sha256=digest(fixture), widened=MODES, skew_ps=SKEW_PS, cases={})
    with (BUILD/"samples.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, COLUMNS, lineterminator="\n")
        writer.writeheader()
        for case, modes in CASES.items():
            record = report["cases"][case] = {}
            for mode in modes:
                dest = BUILD/case/mode
                log = (dest/"run.log").read_text().splitlines()
                version, = [line.split()[0] for line in log
                            if line.startswith("ngspice-") and line.endswith(" done")]
                if version != report.setdefault("simulator", version):
                    raise ValueError("mixed simulator versions")
                rows, current, aperture, overruns = measure(case, mode, data[case])
                (dest/"samples.json").write_text(json.dumps(rows, indent=2)+"\n")
                for row in rows:
                    writer.writerow(dict(row, case=case, mode=mode, errors=" ".join(row["errors"])))
                info = record[mode] = dict(
                    summary(rows), vdd=current, aperture=aperture, reset_overruns=overruns,
                    deck_sha256=digest(dest/"run.sp"), models_sha256=digest(dest/"models.spice"),
                    devices_sha256=digest(dest/"and.spice"),
                    trace_sha256=payload_sha256(dest/"trace.raw"))
                if mode == "base":
                    control = rows
                elif mode in ("wide", "selected") and case in CORNERS:
                    info["changes"] = compare(control, rows, MODES[mode])
                print(case, mode, info["failed_events"], info["wrong_reads"], flush=True)
    report["samples_sha256"] = digest(BUILD/"samples.csv")
    (BUILD/"results.json").write_text(json.dumps(report, indent=2, allow_nan=False)+"\n")


if __name__ == "__main__":
    collect()
