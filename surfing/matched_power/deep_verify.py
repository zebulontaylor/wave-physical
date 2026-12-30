"""Check every D, Q and clock in pipe6 and integrate its signed supply samples."""

import argparse
import gzip
from hashlib import sha256
import json
from math import fsum, isfinite
import os
from pathlib import Path
import re
import shutil
from struct import iter_unpack
from tempfile import TemporaryDirectory

from surfing.matched_power import deep, deep_limits, energy, measure
from surfing.readout import registered
from surfing.reference import hd
from surfing.reference.measure import energy as partition
from surfing.tile import run, trace

HERE = Path(__file__).resolve().parent
LAYOUT = dict(def_sha256="ca85fc76eafefc9486d561e5136fc1fcf717c6c246707171fb0055db28de12a9",
              die_um=[280.0, 280.0], rows_um2=67039.296, occupied_um2=23233.5328)


def layout(library, counts):
    """Reconcile all DEF instances with the routed netlist and pinned HD LEF."""
    from surfing.area import def_counts as dc

    lef = library/"sky130hd_std_cell.lef"
    if dc.digest(lef) != dc.HD["sha256"][lef.name]:
        raise ValueError("expected the pinned HD LEF")
    widths = dc.sites(lef, 2.72)
    placed = dc.placement(deep.ROUTE/"routed.def", widths, {})
    cells = {k.removeprefix(dc.PREFIX): n for k, n in placed.pop("counts").items()}
    if counts != {k: n for k, n in cells.items() if not k.startswith(("tapvpwrvgnd_", "fill_"))}:
        raise ValueError("DEF does not match simulated cells")
    placed["occupied_um2"] = round(dc.SITE*sum(widths[k]*n for k, n in counts.items()), 4)
    return placed


def collect(work, period, stress, library):
    """Rebuild all inputs in scratch before interpreting the raw transient."""
    with TemporaryDirectory(dir=work) as scratch:
        fresh = Path(scratch)
        for size in (1, *deep.MODELS):
            file = f"{hd.PREFIX}clkinv_{size}.spice"
            shutil.copyfile(work/file, fresh/file)
        deck, flops, row = deep.circuit(fresh, period, stress=stress)
        files = {k: hd.digest(fresh/k) for k in ("hd.spice", "models.spice", "dummy.spice")}
        if ((work/"run.sp").read_text() != deck or files != {k: hd.digest(work/k) for k in files}):
            raise ValueError("changed pipe6 simulation inputs")
    log = (work/"run.log").read_text()
    rows = re.findall(r"no\. of data rows\s*:\s*(\d+)", log, re.I)
    if len(rows) != 1 or re.search("warning|error|abort", log, re.I):
        raise ValueError("unexpected ngspice diagnostics")
    raw = work/"trace.raw"
    with raw.open("rb") as f:
        simulator = re.search(rb"ngspice-[\d.]+", f.read(512))[0].decode()
    t, s = trace.read_raw(raw, row["source"]["stop_ps"])
    if len(t) != int(rows[0]) or len(s) != 106 + 3*len(flops):
        raise ValueError("incomplete samples")
    output = measure.observe(t, s, flops, row, widths=deep.WIDTHS, internal_at_next=True,
                             timing_check=deep_limits.timing)
    row.update(layout=layout(library, row["annotation"]["counts"]), deck_sha256=hd.digest(work/"run.sp"),
               includes_sha256=files, samples=len(t), samples_sha256=trace.payload_sha256(raw),
               ngspice=simulator, output=output)
    return row, t, s["i(vdd)"]


def validate(row):
    archive = json.loads(deep.ARCHIVE.read_bytes())
    ref = json.loads((HERE/"results.json").read_bytes())["pipe2d"]
    src = row["source"]
    period = src["period_ps"]
    words = registered.operands("tile", stress=row["stress"])
    count = len(words) + deep.DEPTH
    for key in ("supply_v", "corner", "temperature_c", "step_ps", "ramp_ps", "output_load_ff",
                "data_offset_ps", "ngspice"):
        if row[key] != ref[key]:
            raise ValueError(f"incompatible comparison parameter {key}")
    for name in ("hd.spice", "models.spice"):
        if row["includes_sha256"][name] != ref["includes_sha256"][name]:
            raise ValueError(f"different model {name}")
    a = row["annotation"]
    case = archive["cases"]["tt_1379"]
    if (row["trial_sha256"] != archive["trial_sha256"] or not case["passed"] or archive["exit_code"]
            or case["expected_latency"] != deep.DEPTH or period < case["period_ps"]
            or archive["stage_widths"] != list(deep.WIDTHS.values())
            or a["route_sha256"] != {k: archive["route_sha256"][k] for k in ("routed.v", "routed.spef")}
            or row["layout"] != LAYOUT or row["area_um2"] != archive["area_um2"]
            or a["counts"]["dfxtp_1"] != sum(deep.WIDTHS.values())
            or a["cells"] != 1809 or sum(a["counts"].values()) != a["cells"]
            or (a["resistors"], a["ground_caps"], a["coupling_caps"]) != (6664, 7621, 7817)
            or src != dict(period_ps=period, rise_ps=200, words=words+[words[-1]]*deep.DEPTH,
                           stop_ps=200+(count-1)*period+max(2600, period+100))
            or row["high_ps"] != period/2):
        raise ValueError("incompatible pipeline or stimulus")
    out = row["output"]
    left, right = out["common_ps"]
    if (out["words"] != [run.graph.reference("tile", word) for word in words]
            or out["read_ps"] != deep.DEPTH*period + .9*period
            or not left + 20 <= out["read_ps"] <= right - 20):
        raise ValueError("incorrect or unguarded output word")
    negative = {}
    streams = {k: [int(x, 16) for x in values] for k, values in out["midpoint_hex"].items()}
    streams.update(launch=words, result=out["words"])
    for stage, (name, width) in enumerate(deep.WIDTHS.items()):
        stream = streams[name]
        bank = out["banks"][name]
        if (len(stream) != len(words) or any(not 0 <= w < 1 << width for w in stream)
                or not row["stress"] and stream[-2] != stream[-1]
                or out["checks"][name] != width*(count-stage)
                or out["q_transitions"][name] != sum((a^b).bit_count() for a, b in zip(stream, stream[1:]))
                or bank != deep_limits.timing(bank["measured_ps"], "result")):
            raise ValueError(f"inconsistent reads or constraints for {name}")
        if min(bank["margin_ps"].values()) < 0:
            negative[name] = {k: v for k, v in bank["margin_ps"].items() if v < 0}
        for field in ("setup", "hold"):
            where = out["tightest_data"][name][field]
            edge = where["clock_ps"]
            start, stop = where["valid_ps"]
            root = src["rise_ps"] + (where["launch"] + stage) * period
            available = edge - start if field == "setup" else stop - edge
            if (not 0 <= where["launch"] < count - stage or not 0 <= where["bit"] < width
                    or not root < edge < root + .9*period or not start <= edge <= stop
                    or abs(available - where["available_ps"]) > .0011
                    or where["available_ps"] != bank["measured_ps"][field][0]):
                raise ValueError(f"inconsistent {name} {field} check")
    for miss in out["unsettled_q"]:
        name, i, bit = miss["bank"], miss["launch"], miss["bit"]
        level = miss["expected"]
        v = miss["volts"]
        if (not 0 <= bit < deep.WIDTHS[name] or not 0 <= i < count-list(deep.WIDTHS).index(name)
                or level != ((streams[name][min(i, len(words)-1)] >> bit) & 1) or len(v) != 2
                or not all((x > .9) == level for x in v)
                or all(x >= 1.62 if level else x <= .18 for x in v)):
            raise ValueError("inconsistent unsettled Q")
    return negative


def supply(row, t, amps):
    src = row["source"]
    count = len(src["words"])
    useful = count-deep.DEPTH
    period = src["period_ps"]
    if (len(t) != row["samples"] or len(t) != len(amps) or t[0] != 0
            or not all(map(isfinite, (*t, *amps)))
            or abs(t[-1]-src["stop_ps"]) > .001
            or t[-1] <= src["rise_ps"] + count*period
            or any(not 0 < b-a <= 5.001 for a, b in zip(t, t[1:]))):
        raise ValueError("wrong pipe6 sample times")
    edges = [src["rise_ps"] + i*period for i in range(count+1)]
    result = partition(t, amps, 1.8, edges)
    total = -1.8*fsum((b-a)*(x+y)/2 for a, b, x, y in zip(t, t[1:], amps, amps[1:]))
    if round(total, 6) != result["supply_energy_pj"]:
        raise ValueError("window integral differs from whole-trace energy")
    cycles = result["root_intervals_pj"]
    tail = cycles.pop()

    def window(indices):
        if not indices:
            return None
        pj = fsum(cycles[k] for k in indices)/len(indices)
        return dict(indices=list(indices), mean_pj=round(pj, 6), mean_mw=round(1000*pj/period, 6))

    leading = list(range(3, 6))
    changed = [i for i in leading if src["words"][i] != src["words"][i-1]]
    return dict(**result, tail_pj=tail, useful=useful, burst_pj_per_tile=round(total/useful, 6),
                burst_mean_mw=round(1000*total/t[-1], 6), peak_sample_mw=round(-1800*min(amps), 6),
                indexed_launch=window(leading), indexed_changed=window(changed),
                simultaneous=window(range(deep.DEPTH, useful)),
                capture=window(range(deep.DEPTH, count)))


def verify(folder, stem):
    row = json.loads((folder/(stem+".json")).read_bytes())
    data = gzip.decompress((folder/(stem+".iv.gz")).read_bytes())
    if sha256(data).hexdigest() != row["iv_sha256"]:
        raise ValueError("different pipeline current trace")
    if supply(row, *zip(*iter_unpack("<dd", data))) != row["energy"]:
        raise ValueError("different pipe6 supply measurements")
    negative = validate(row)
    if (negative != row["negative_slack_ps"]
            or row["passed"] != (not negative and not row["output"]["unsettled_q"])):
        raise ValueError("incorrect guarded verdict")
    return row


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", type=Path)
    parser.add_argument("--period", type=int, default=deep.PERIOD)
    parser.add_argument("--stress", action="store_true")
    parser.add_argument("--out", type=Path, default=HERE)
    args = parser.parse_args()
    stem = f"pipe6_{args.period}" + ("_stress" if args.stress else "")
    if args.record:
        row, t, i = collect(args.record, args.period, args.stress, Path(os.environ["SKY130HD"]))
        errors = validate(row)
        args.out.mkdir(parents=True, exist_ok=True)
        row.update(negative_slack_ps=errors, passed=not errors and not row["output"]["unsettled_q"],
                   energy=supply(row, t, i),
                   iv_sha256=energy.save_current(args.out/(stem+".iv.gz"), t, i))
        (args.out/(stem+".json")).write_text(json.dumps(row, indent=2, allow_nan=False)+"\n")
    report = verify(args.out, stem)
    if report["source"]["period_ps"] != args.period or report["stress"] != args.stress:
        raise ValueError("wrong archived case")
    print(json.dumps(dict(passed=report["passed"], errors=report["negative_slack_ps"],
                          unsettled_q=report["output"]["unsettled_q"],
                          energy=report["energy"]), indent=2))
    raise SystemExit(int(not report["passed"]))
