"""Reintegrate matched holdouts and compare four copies with an earlier tile budget."""

import argparse
import gzip
import json
from math import ceil
from pathlib import Path
from statistics import mean

from .current import integrate
from .trial import HERE, setting


def compare(root):
    pilot = json.loads((root/"pilot/results.json").read_text())
    rows = {}
    for case in ("low", "control"):
        r = json.loads((root/case/"results.json").read_text())
        words, mv, period, high, offset, read = setting(case, pilot)
        src = r["source"]
        if (r["verdict"] != "pass" or r["errors"] or not r["q"]["fixed"]
                or r["read_ps"] != read or r["q"]["read_ps"] != read
                or min(r["q"]["margin_ps"]) < 20 or src["words"] != words
                or src["period_ps"] != period or src["high_ps"] != high
                or r["supply_v"] != mv/1000 or r["data_offset_ps"] != offset):
            raise ValueError(f"{case} did not pass at its fixed setting")
        for key in ("graph_sha256", "includes_sha256", "corner", "temperature_c", "cells",
                    "step_ps", "annotation", "ngspice"):
            if r[key] != pilot[key]:
                raise ValueError(f"different {key} in {case}")
        raw = gzip.decompress((root/case/"current.iv.gz").read_bytes())
        if integrate(raw, r) != r["energy"]:
            raise ValueError(f"incorrect energy in {case}")
        rows[case] = r
    source = rows["low"]["source"]
    if source != rows["control"]["source"]:
        raise ValueError("expected identical traffic and clock")
    words, period = source["words"], source["period_ps"]
    start = max(ceil(r["read_ps"]/period) for r in rows.values())
    reference = json.loads((HERE.parent/"matched_power/results.json").read_text())["energy"]
    # The older pipe2d stream repeats its last input, so the changed-input
    # comparison covers only the two earlier occupied cycles in both runs.
    changed = reference["occupied_changed_root_indices"]
    if (reference["occupied_root_indices"] != list(range(start, len(words)))
            or any(words[i] == words[i-1] for i in changed)):
        raise ValueError("unmatched accounting intervals")
    result = dict(launches_million_per_s=round(1e6/period, 6), occupied_start=start)
    for name, r in rows.items():
        total = r["energy"]["total"]
        cycles = total["cycles_pj"]
        result[name] = dict(burst_pj=total["per_launch_pj"],
                            clock_pj=r["energy"]["clock"]["per_launch_pj"],
                            occupied_pj=round(mean(cycles[start:]), 6),
                            occupied_mw=round(1000*mean(cycles[start:])/period, 6),
                            changed_pj=round(mean(cycles[i] for i in changed), 6))
    result["burst_saving_pct"] = round(100*(1-rows["low"]["energy_pj"]/rows["control"]["energy_pj"]), 4)
    budgets = {}
    for key, baseline in (("burst_pj", "burst_pj_per_tile"),
                          ("occupied_pj", "occupied_pj_per_cycle"),
                          ("changed_pj", "occupied_changed_pj_per_cycle")):
        prior = reference["pipe2d"][baseline]
        copies = 4*result["low"][key]
        budgets[key] = dict(budget_2x=round(2*prior, 6), budget_4x=round(4*prior, 6),
                            four_copies=round(copies, 6), remaining_4x=round(4*prior-copies, 6))
    return dict(result, independent_dot_projection=budgets)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, nargs="?", default=HERE/"evidence")
    print(json.dumps(compare(parser.parse_args().root), indent=2, allow_nan=False))
