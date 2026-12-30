"""Check one common read delay per corner on the extracted inset cells."""

from argparse import ArgumentParser
from pathlib import Path
import json
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.lean import connected
from surfing.tile.trace import read_raw
from surfing.optimized.rates import read_trial, dump
from surfing.compact.verify import endpoints, receivers
from surfing.lean.archive import summary
from surfing.lean_pvt.signals import carry, clocks
from surfing.trim.chain import apply_trim

BUILD = HERE.parents[1] / "build/surfing/lean_pvt"
PROFILE = "inset_gds"

# Corner, period, data ramp center, common read (ps), post-launch width code.
CASES = {
    "dot_ff": ("ff", 330, 40, 920, None),
    "dot_ss": ("ss", 1700, 180, 5100, None),
    "dot_ss2040": ("ss", 2040, 120, 4480, None),
    "dot_ss_w085": ("ss", 2040, 120, 4900, "w0.85"),
    "ff": ("ff", 304, 40, 912, None),
    "tt100": ("tt", 520, 70, 1520, "w0.95"),
    "tt175": ("tt", 520, 70, 1520, "w0.95"),
    "tt185": ("tt", 520, 70, 1520, "w0.95"),
    "tt_w095": ("tt", 520, 70, 1510, "w0.95"),
    "ff_w095": ("ff", 330, 40, 950, "w0.95"),
    "ss_w095": ("ss", 2040, 120, 4800, "w0.95"),
    "ss1800_w095": ("ss", 1800, 120, 4700, "w0.95"),
    "ff330_tail3_w095": ("ff", 330, 40, 970, "w0.95"),
    "ss1800_tail3_w095": ("ss", 1800, 120, 4800, "w0.95"),
}


def controls(d, row, time, signals):
    """Check integer periods and the nominal 25 °C read on the hot waveform."""
    records = []
    points = [(2, 0)]
    if row["read_shift_ps"]:
        points.append((3, 0))
    if d["temperature_c"] == 100:
        points.append((3, CASES["tt_w095"][3] - 3*d["source"]["period_ps"]))
    for cycles, shift in points:
        trial = read_trial(d, time, signals, row["edges"], cycles, shift)
        if trial["passed"]:
            trial["guard_ps"] = [
                round(min(q["time_ps"]-q["stable_ps"][0] for q in trial["q"]), 3),
                round(min(q["stable_ps"][1]-q["time_ps"] for q in trial["q"]), 3)]
        trial["guarded"] = trial["passed"] and min(trial["guard_ps"]) >= 20
        records.append(trial)
    return records


def supply(d, volts):
    """Scale VDD, clock, clear and all held data sources together."""
    src = d["source"]
    words, period = src["words"], src["period_ps"]
    roots = [src["rise_ps"] + i*period for i in range(len(words))]
    shifted = [r + period//5 + d["data_offset_ps"] for r in roots]

    def sources(v):
        clock = connected.run.stimuli(range(64), words, roots, period, v)
        data = connected.run.stimuli(range(64), words, shifted, period, v)
        return "\n".join([f"Vdd vdd 0 {v}", *clock[:2], *data[2:]])

    old = sources(d["supply_v"])
    if d["deck"].count(old) != 1:
        raise ValueError("Expected the complete held-input source block")
    return dict(d, deck=d["deck"].replace(old, sources(volts)), supply_v=volts)


def circuit(case):
    corner, period, offset, _, code = CASES[case]
    if case.endswith("_tail3_w095"):
        return "tail3_w095", connected.design.drive(
            connected.circuit("tail3_w095", period, corner), offset)
    kind = "dot4_cut2" if case.startswith("dot_") else "cut2"
    d = connected.design.drive(connected.circuit(kind, period, corner), offset)
    if case in ("tt175", "tt185"):
        d = supply(d, 1.75 if case == "tt175" else 1.85)
    if case == "tt100":
        if d["deck"].count(".temp 25\n") != 1:
            raise ValueError("Expected the 25 °C reference deck")
        d = dict(d, deck=d["deck"].replace(".temp 25\n", ".temp 100\n"), temperature_c=100)
    return kind, apply_trim(d, code) if code else d


def check(case, dest, simulate=False):
    corner, period, _, delay, _ = CASES[case]
    shift = delay - 3*period
    kind, d = circuit(case)
    if simulate:
        dest.mkdir(parents=True, exist_ok=False)
    connected.simulate(d, PROFILE, dest, saved=not simulate)
    row = connected.measure_design(d, kind, PROFILE, dest, 3, shift)
    t, v = read_raw(dest/"trace.raw", d["source"]["stop_ps"])
    row["clock_windows"] = clocks(d, t, v, allow_runts=not row["accepted"])
    if not row["accepted"] and d["name"] == "tile":
        from surfing.trim.run import aperture
        row.setdefault("diagnostic", {})["q"] = aperture(d, t, v)
        if row.get("failure", {}).get("kind") == "storage":
            row["diagnostic"]["scheduled_read"] = read_trial(d, t, v, row["edges"], 3, shift)
    row["control_reads"] = controls(d, row, t, v)
    if d["name"] == "dot4" and corner == "ss":
        row["carry"] = carry(d, t, v)
    if "guard_ps" in row:
        before, after = row["guard_ps"]
        row["common_read_ps"] = [round(delay-before, 3), round(delay+after, 3)]
        if d["name"] == "tile" and row["accepted"]:
            row["all_inputs_before_first_output"] = check_overlap(row, d)
    return row


def check_overlap(row, d):
    """Distinguish concurrent arithmetic from the stronger first-output criterion."""
    from surfing.tile.measure import graph
    from surfing.tile.trace import events
    traces = row["edges"]
    data = dict(row, capture_cycles=row["read_cycles"], capture_shift_ps=row["read_shift_ps"])
    expected = [graph.reference("tile", word) for word in row["source"]["words"]]
    receivers(data, expected, traces["clk"]["rise_ps"])
    inputs = [events(pair, traces) for pair in d["pins"]["inputs"]]
    outputs = [events(pair, traces) for pair in d["pins"]["outputs"]]
    leads = []
    if len(row["overlap"]) != len(expected)-1:
        raise ValueError("Missing launch boundary")
    for j, old in enumerate(row["overlap"], 1):
        last = max(stream[j][0] for stream in inputs)
        prior = [stream[j-1][0] for stream in outputs]
        first_lead, last_lead = round(min(prior)-last, 3), round(max(prior)-last, 3)
        if (old["before_first_old_output_ps"] != first_lead or
                old["before_last_old_output_ps"] != last_lead or last_lead <= 0 or
                min(old["old_arithmetic_high"], old["old_arithmetic_pending"]) <= 0):
            raise ValueError(f"Unverified arithmetic overlap on launch {j}")
        leads.append(first_lead)
    if min(leads) > 0:
        endpoints(data, d)
        return True
    return False


def result(case, row):
    info = summary(row)
    info["corner"] = CASES[case][0]
    info["spine_wn_um"] = row["spine_wn_um"]
    if row["name"] == "tile" and CASES[case][-1] == "w0.95":
        from surfing.area.fanout import drawings
        layouts, _, _ = drawings()
        if (row["inventory"]["clock_cells"]["inv wn=0.95"] != 96 or
                layouts["spine_inv_wn0.95"]["area_um2"] != layouts["spine_inv_wn1.15"]["area_um2"]):
            raise ValueError("Post-launch inverters no longer fit the inset area budget")
    info["clock_windows"] = row["clock_windows"]
    if "overlap" in row:
        info["min_last_output_lead_ps"] = min(o["before_last_old_output_ps"] for o in row["overlap"])
    info["control_reads_ps"] = {str(x["cycles"]*info["period_ps"]+x["shift_ps"]): x["guarded"]
                                for x in row["control_reads"]}
    for field in ("carry", "common_read_ps", "all_inputs_before_first_output"):
        if field in row:
            info[field] = row[field]
    return info


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=CASES)
    parser.add_argument("--work", type=Path, help="location of the staged deck and waveform")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--simulate", action="store_true", help="simulate in a fresh directory")
    mode.add_argument("--save", action="store_true", help="archive after a matching remeasurement")
    args = parser.parse_args()
    case = args.case
    dest = args.work or BUILD/case
    row = check(case, dest, args.simulate)
    path = BUILD/case/"measurements.json"
    if args.save:
        if row != json.loads(path.read_bytes()):
            raise ValueError("Measurements changed on replay")
        dump(HERE/"traces"/f"{case}.json", row, small=True)
    else:
        dump(path, row, small=True)
    print(json.dumps(result(case, row), indent=2))
    return int(not (row["accepted"] and row.get("all_inputs_before_first_output", True)))


if __name__ == "__main__":
    raise SystemExit(main())
