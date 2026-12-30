"""Record and replay the matched control and the registered compiler's holdout."""

from argparse import ArgumentParser
import json
from pathlib import Path

from surfing.fec import report, streams
from surfing.fec.streams import digest, read, require
from surfing.matched_power import energy
from . import check, current, deck

HERE = Path(__file__).resolve().parent
EVIDENCE = HERE/"evidence"
WAVES = {"fec4": "coupled4", "pow3": "coupledPow3"}


def stem(name, period, phase):
    return f"{name}_{period}_{phase}"


def validate(row):
    name = row["name"]
    graph, items = deck.vectors(name)
    depth = len(deck.banks(name))-1
    drain = max(3, depth)
    trial, top, wave = deck.DESIGNS[name]
    control = read(deck.ROOT/"pareto/fec"/(trial+".json"))
    tt = control["tradeoff"]["tt"]
    a = row["annotation"]
    require(a["trial"] == trial and control["top"] == top and a["trial_sha256"] == control["trial_sha256"]
            and control["sha256"]["routed.v"] == a["route_sha256"]["routed.v"]
            and a["area_um2"] == control["area_um2"] and tt["gate"]["passed"]
            and tt["gate"]["checked"] == 10000 and tt["gate"]["depth"] == depth
            and min(a[k] for k in ("resistors", "ground_caps", "coupling_caps")) > 0,
            "different routed control or gate result")
    widths = a["widths"]
    require([widths[k] for k in deck.banks(name)] == control["stage_widths"]
            and sum(widths.values()) == sum(n for k, n in a["cells"].items() if k.startswith("dfxtp_"))
            and a["cells"].get("dfxtp_4", 0) == (10 if name in deck.WIDE else 0)
            and row["clock_masks"] == check.clock_masks(row), "different register bank or clock load")
    words = [x for x, _ in items]
    expected = [y for _, y in items]
    source = row["source"]
    period = source["period_ps"]
    tail = max(5*period, (10+2*graph["depth"])*deck.emit.PERIOD_PS["tt"]//6)
    require(source == dict(words=words+[words[-1]]*drain, rise_ps=200, period_ps=period,
                           high_ps=period/2, stop_ps=200+(7+drain)*period+tail)
            and period >= tt["period_ps"] and row["high_ps"] == period/2
            and -period/2+40 <= row["data_offset_ps"] <= -40
            and row["stream_sha256"] == digest(streams.HERE/wave/"holdout.hex")
            and row["step_ps"] == 5 and row["ramp_ps"] == 80 and a["output_load_ff"] == 6
            and row["supply_v"] == 1.8 and row["temperature_c"] == 25 and row["corner"] == "tt"
            and row["cycles"] == depth and row["useful"] == len(words) == 8 and row["expected"] == expected,
            "different stream or TT boundary")
    require(row["read_ps"] == round((depth+.9)*period, 3)
            and row["banks"]["result"]["expected"] == expected+[expected[-1]]*(drain-depth)
            and row["banks"]["launch"]["expected"] == source["words"], "wrong control read")
    errors = row["errors"]
    require(row["passed"] == (not errors), "different verdict")
    for j, key in enumerate(deck.banks(name)):
        bank = row["banks"][key]
        bound = check.timing(bank["measured_ps"], j, period, wide=j == 0 and name in deck.WIDE)
        levels = bank["expected"]
        require(all(bank[k] == v for k, v in bound.items()) and len(levels) == len(source["words"])-j
                and levels[deck.USEFUL:] == [levels[deck.USEFUL-1]]*(drain-j)
                and all(0 <= v < 1 << widths[key] for v in levels)
                and bank["checks"] == widths[key]*len(levels), f"different {key} timing or coverage")
        for kind, event in bank["tightest"].items():
            edge, (left, right) = event["clk_ps"], event["band_ps"]
            dt = edge-left if kind == "setup" else right-edge
            require(abs(event["ps"]-dt) <= .0011 and event["ps"] == bank["measured_ps"][kind][0],
                    f"wrong {key} {kind} witness")
        negative = {k: v for k, v in bank["margin_ps"].items() if v < 0}
        require(negative == errors.get("timing/"+key, {}), f"missing {key} timing veto")
        changes = sum((a^b).bit_count() for a, b in zip(levels, levels[1:]))
        if not errors:
            require(changes == bank["toggles"], "missing or extra Q edge")
    if not errors:
        left, right = row["common_ps"]
        require(left + check.GUARD <= row["read_ps"] <= right - check.GUARD, "invalid read guard")
        masks = row["clock_masks"]
        require(all(not c["bad_crossings"]
                    and max(c["rise_slew_ps"] + c["fall_slew_ps"]) <= masks["max_slew_ps"]
                    for c in row["clocks"].values()), "bad clock crossing or slew")
        require(all(not q["limit_ff"] or q["load_ff"] <= q["limit_ff"] for q in masks["nets"].values()),
                "overloaded clock")
    return tt["period_ps"]


def control(folder, name, period, phase, work=None):
    key = stem(name, period, phase)
    path = folder/(key+".json")
    iv = folder/(key+".iv.gz")
    if work:
        row, t, i = check.collect(work, name, period, phase)
        validate(row)
        row.update(energy=current.stats(row, t, i), iv_sha256=energy.save_current(iv, t, i))
        report.write(path, row)
    row = read(path)
    require(row["name"] == name and row["source"]["period_ps"] == period and row["data_offset_ps"] == phase,
            "incorrect case name")
    validate(row)
    current.verify(row, row, iv)
    return row


def wave(folder, name, raw=None):
    base = report.CASES/WAVES[name]
    summary = report.compare(base)
    record = base/"holdout"/"results.json"
    row = read(record)
    require(summary["coupled"] and summary["route"] == deck.DESIGNS[name][2]
            and summary["verified"] == row["passed"], "unverified coupled hardware")
    path = folder/(name+"_wave.json")
    iv = folder/(name+"_wave.iv.gz")
    if raw:
        data = current.record(row, raw, iv)
        data.update(results_sha256=digest(record), schedule_sha256=summary["schedule_sha256"])
        report.write(path, data)
    saved = read(path)
    require(saved["results_sha256"] == digest(record) and saved["schedule_sha256"] == summary["schedule_sha256"],
            "different holdout or schedule")
    data = current.verify(row, saved, iv)
    require(abs(data["supply_energy_pj"]-row["energy_pj"]) < .000002, "different compiler energy")
    return dict(row, energy=data)


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("name", choices=deck.DESIGNS)
    p.add_argument("--period", type=int)
    p.add_argument("--phase", type=int)
    p.add_argument("--record", type=Path, help="completed conventional run directory or surfing trace.raw")
    p.add_argument("--out", type=Path, default=EVIDENCE)
    args = p.parse_args()
    if args.record:
        args.out.mkdir(exist_ok=True, parents=True)
    if args.period is None:
        if args.phase is not None or args.name not in WAVES:
            p.error("expected a wave name alone or a control with period and phase")
        result = wave(args.out, args.name, args.record)
    else:
        if args.phase is None:
            p.error("provide the data phase")
        result = control(args.out, args.name, args.period, args.phase, args.record)
    print(json.dumps({k: result[k] for k in ("passed", "errors", "energy")}, indent=2))
    raise SystemExit(int(not result["passed"]))
