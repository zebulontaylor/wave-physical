"""Compare guarded TT FEC results and print the measured mismatches in clocking."""

from argparse import ArgumentParser
import json
from pathlib import Path

from surfing.fec.streams import require
from . import archive, deck


def pair(pipe, wave):
    expected = deck.DESIGNS[pipe["name"]][2]
    a, b = pipe["source"], wave["source"]
    require(wave["name"] == expected and wave["annotation"]["coupled"]
            and wave["annotation"]["mode"] == "extracted", "wrong surfing route")
    require(a["words"] == b["words"] and a["rise_ps"] == b["rise_ps"]
            and pipe["expected"] == wave["expected"][:wave["useful"]]
            and all(pipe[k] == wave[k] for k in ("corner", "step_ps", "useful", "temperature_c",
                                                  "supply_v", "ngspice"))
            and all(pipe["includes_sha256"][k] == wave["includes_sha256"][k]
                    for k in ("hd.spice", "models.spice"))
            and pipe["annotation"]["output_load_ff"] == wave["annotation"]["output_load_ff"],
            "different stimulus, simulator or devices")
    require(pipe["data_offset_ps"] == wave["data_offset_ps"] and pipe["ramp_ps"] == 80
            and wave["interface"]["port"]["slew_ps"] == [48, 48], "different input phase or slew")
    aligned = max(pipe["cycles"], wave["cycles"])
    metric = "common_changed" if aligned == 3 else "occupied_changed"
    both = [pipe, wave]
    require(pipe["energy"][metric]["indices"] == wave["energy"][metric]["indices"],
            "different occupied clocks")
    result = {}
    for name, row in zip(("control", "surfing"), both, strict=True):
        src = row["source"]
        values = row["energy"]
        period = src["period_ps"]
        result[name] = dict(passed=row["passed"], period_ps=period, high_ps=row["high_ps"],
                            low_ps=period-row["high_ps"], data_offset_ps=row["data_offset_ps"],
                            cycles=row["cycles"], read_ps=row["read_ps"], stop_ps=src["stop_ps"],
                            area_um2=row["annotation"]["area_um2" if name == "control" else "cell_area_um2"],
                            burst_pj_per_item=values["burst_pj_per_item"], burst_mean_mw=values["burst_mean_mw"],
                            highest_sample_mw=values["peak_sample_mw"], aligned=values[metric],
                            common_changed=values["common_changed"], own_occupied=values["occupied"])
    result["same_clock"] = a["period_ps"] == b["period_ps"] and pipe["high_ps"] == wave["high_ps"]
    if all(row["passed"] for row in both):
        p, w = pipe["energy"], wave["energy"]
        result["surfing_over_control"] = dict(
            burst_energy=round(w["burst_pj_per_item"]/p["burst_pj_per_item"], 6),
            aligned_energy=round(w[metric]["mean_pj"]/p[metric]["mean_pj"], 6),
            common_changed_energy=round(w["common_changed"]["mean_pj"]/p["common_changed"]["mean_pj"], 6),
            aligned_power=round(w[metric]["mean_mw"]/p[metric]["mean_mw"], 6),
            area=round(result["surfing"]["area_um2"]/result["control"]["area_um2"], 6),
            nominal_launch_rate=round(a["period_ps"]/b["period_ps"], 6),
        )
    return result


def compare(folder, name, period):
    wave = archive.wave(folder, "fec4" if name == "fec4" else "pow3")
    control = archive.control(folder, name, period, wave["data_offset_ps"])
    return pair(control, wave)


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("name", choices=deck.DESIGNS)
    p.add_argument("period", type=int, help="control period, ps")
    p.add_argument("--evidence", type=Path, default=archive.EVIDENCE)
    args = p.parse_args()
    result = compare(args.evidence, args.name, args.period)
    print(json.dumps(result, indent=2))
    raise SystemExit(int("surfing_over_control" not in result))
