"""Re-read full transients, retain the connected edge lists and price the same graph."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from surfing.lean import connected, family

HERE = family.HERE
BUILD = family.BUILD

# The suffix _sN asks for a second receiver read N ps after the three-period edge.
CASES = {
    "pruned_primary_tt_480": ("pruned", "primary", 480, None),
    "cut2_strong_tt_480_d70": ("cut2", "strong", 480, 70),
    "cut2_strong_tt_480_d70_s-80": ("cut2", "strong", 480, 70),
    "cut2_strong_gds_tt_480_d70": ("cut2", "strong_gds", 480, 70),
    "cut2_inset_gds_tt_480_d70": ("cut2", "inset_gds", 480, 70),
    "cut2_strong_gds_tt_480_d70_s20": ("cut2", "strong_gds", 480, 70),
    "cut2_inset_gds_tt_480_d70_s20": ("cut2", "inset_gds", 480, 70),
    "cut2_inset_gds_tt_480_d70_s40": ("cut2", "inset_gds", 480, 70),
    "tail3_inset_gds_tt_430_d70": ("tail3", "inset_gds", 430, 70),
    "tail3_inset_gds_tt_430_d70_s215": ("tail3", "inset_gds", 430, 70),
    "tail3_w095_inset_gds_tt_480_d70": ("tail3_w095", "inset_gds", 480, 70),
    "tail3_w095_inset_gds_tt_460_d70": ("tail3_w095", "inset_gds", 460, 70),
    "tail3_w095_inset_gds_tt_460_d70_s120": ("tail3_w095", "inset_gds", 460, 70),
    "tail3_w095_inset_gds_tt_440_d70": ("tail3_w095", "inset_gds", 440, 70),
    "tail3_w095_inset_gds_tt_440_d70_s180": ("tail3_w095", "inset_gds", 440, 70),
    "tail3_h240_inset_gds_tt_440_d70": ("tail3_h240", "inset_gds", 440, 70),
    "tail3_h240_inset_gds_tt_440_d70_s180": ("tail3_h240", "inset_gds", 440, 70),
    "tail3_w095_inset_gds_tt_480_d70_s100": ("tail3_w095", "inset_gds", 480, 70),
    "tail3_w095_inset_gds_tt_480_d70_s60": ("tail3_w095", "inset_gds", 480, 70),
    "cut2_inset_gds_tt_520_d70": ("cut2", "inset_gds", 520, 70),
    "cut2_inset_gds_tt_520_d70_s-60": ("cut2", "inset_gds", 520, 70),
    "cut2_inset_gds_tt_440_d70": ("cut2", "inset_gds", 440, 70),
    "dot4_cut2_short_gds_tt_480_d70": ("dot4_cut2", "short_gds", 480, 70),
    "dot4_short_tt_460": ("dot4", "short", 460, None),
}


def pricing(r):
    if r["name"] != "tile":
        return {}
    spec = json.loads((family.SURF/"area/dense.json").read_bytes())
    key = r["variant"].removesuffix("_w095").removesuffix("_h240")+"_"+r["profile"].removesuffix("_gds")
    if r["variant"].endswith("_w095"):
        from surfing.area.fanout import drawings
        layouts, _, _ = drawings()
        if (r["inventory"]["clock_cells"]["inv wn=0.95"] != 96 or
                layouts["spine_inv_wn0.95"]["area_um2"] != layouts["spine_inv_wn1.15"]["area_um2"]):
            raise ValueError("Cannot reuse the untrimmed inverter area")
    row = spec["designs"][key]
    if row["graph_sha256"] != r["graph_sha256"] or row["pads"] != r["inventory"]["pads"]:
        raise ValueError("Priced graph differs from the simulated deck")
    expected = dict(row["library_sha256"])
    if r["profile"].endswith("_gds"):
        expected.update(row["extracted_replacements_sha256"])
    for name in ("dual.spice", "keeper.spice", "io.spice", "chain.spice", "fanout.spice"):
        if r["includes_sha256"][name] != expected[name]:
            raise ValueError(f"{name} differs from {key}")
    period = r["source"]["period_ps"]
    if period == 480 and r["data_offset_ps"] is None:
        deck = "deck_sha256"
    else:
        deck = f"tt_{period}_plus70_deck_sha256"
    if deck in row and r["data_offset_ps"] in (70, None):
        digest = r["deck_sha256"]
        if r["variant"].endswith("_w095"):
            base = connected.design.drive(connected.circuit("tail3", period),70)["deck"]
            digest = sha256(base.encode()).hexdigest()
            trimmed = base.replace("inv wn=1.15", "inv wn=0.95")
            if sha256(trimmed.encode()).hexdigest() != r["deck_sha256"]:
                raise ValueError("Trimmed deck differs outside the 96 backbone inverters")
        if row[deck] != digest:
            raise ValueError("Price bound to a different top-level deck")
    return dict(area_key=key, deck_um2=row["deck_um2"], prefill_um2=row["prefill_um2"],
                transistor_count=row["transistor_count"])


def summary(r):
    n = len(r["source"]["words"])
    m = r["input_margins"]["tx_10pct"]
    gaps = r["data_gaps"]
    item = dict(profile=r["profile"], variant=r["variant"], period_ps=r["source"]["period_ps"],
                read_cycles=r["read_cycles"], read_shift_ps=r["read_shift_ps"],
                passed=r["passed"], accepted=r["accepted"], launches=n,
                deck_sha256=r["deck_sha256"], samples_sha256=r["samples_sha256"],
                graph_sha256=r["graph_sha256"], data_center_ps=r["input_margins"]["data_center_ps"],
                launch_guard_ps=[m[k]["ps"] for k in ("fall_to_next_ramp","ramp_end_to_rise")],
                energy_pj_per_launch=round(r["supply_energy_pj"]/n,6),
                worst_gap=max(gaps["worst_by_cell"].values(),key=lambda x:x["residual_v"]),
                missed_reset=gaps["missed_reset"], wrong_sequences=gaps["wrong_sequences"],
                **pricing(r))
    if r.get("q"):
        point = r["read_cycles"]*r["source"]["period_ps"]+r["read_shift_ps"]
        item.update(guard_ps=r["guard_ps"],
                    q_window_ps=[point-r["guard_ps"][0],point+r["guard_ps"][1]])
    if "failure" in r:
        return item | dict(failure=r["failure"])
    return item | dict(data_pulses=n*(len(r["pins"]["inputs"])+sum(
                           len(level) for level in r["pins"]["leaves"][1:])),
                       timing_pulses=n*sum(map(len,r["pins"]["leaves"])),
                       q_bits=n*len(r["pins"]["q"]),
                       min_lead_ps=min(o["before_first_old_output_ps"] for o in r["overlap"]),
                       min_product_lead_ps=min(o["before_first_old_output_ps"] for o in r["product_overlap"]),
                       min_old_arithmetic_high=min(o["old_arithmetic_high"] for o in r["overlap"]),
                       min_active_v=min(l["min_data_peak_v"] for l in r["levels"]),
                       max_quiet_v=max(l["max_inactive_v"] for l in r["levels"]),
                       min_fast_overlap_ps=min(row["with_fast"]["ps"] for row in r["limits"].values()))


def collect(key, folder=None, simulate=False):
    kind, profile, period, offset = CASES[key]
    base = f"{kind}_{profile}_tt_{period}" + (f"_d{offset}" if offset is not None else "")
    suffix = key.removeprefix(base)
    shift = int(suffix.removeprefix("_s")) if suffix else 0
    folder = folder or BUILD/base
    if simulate and shift:
        raise ValueError("Re-use the unshifted transient for a second read")
    r = connected.evaluate(kind, period, profile, folder, saved=not simulate,
                           offset=offset, shift=shift)
    result = summary(r)
    target = HERE/"traces"/(key+".json")
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps(r,separators=(",",":"),allow_nan=False)+"\n")
    return result


def aggregate():
    report = {}
    for path in sorted((HERE/"traces").glob("*.json")):
        name = path.stem
        if name not in CASES:
            raise ValueError(f"Missing setup for {name}")
        result = summary(json.loads(path.read_bytes()))
        result["trace_sha256"] = sha256(path.read_bytes()).hexdigest()
        report[name] = result
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("case", choices=[*CASES,"summary"])
    p.add_argument("--work", type=Path)
    p.add_argument("--simulate", action="store_true")
    args = p.parse_args()
    if args.case == "summary":
        (HERE/"results.json").write_text(json.dumps(aggregate(),indent=2,allow_nan=False)+"\n")
    else:
        result = collect(args.case, args.work, args.simulate)
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
