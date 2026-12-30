"""Archive the minimum electrical margins and hashes from each six-word run."""

import argparse
import json
from pathlib import Path

from surfing.factor_graph.run import check, prepare


def summary(result):
    fields = ("annotation", "source", "data_offset_ps", "corner", "ngspice", "step_ps",
              "samples_sha256", "deck_sha256", "includes_sha256", "coverage", "verdict", "errors",
              "data_extrema", "guarded_read_ps", "common_q_bands_ps", "inputs_at_half_supply",
              "energy_per_launch_pj")
    data = {k: result[k] for k in fields}
    data["first_error"] = {kind: {k: item[k] for k in ("pin", "reason")}
                           for kind, item in result["audit_at_2t"]["first"].items() if kind != "q"}
    for key in ("min_hold_ps", "min_setup_ps"):
        data[key] = result["launch"][key]
    for name in ("tx", "products"):
        if isinstance(result["handoffs"], list):
            data[name+"_lead_ps"] = min(j[name]["lead_rx_ps"] for j in result["handoffs"])
    if "tx" in result["half_supply"]:
        tx = result["half_supply"]["tx"]
        data["min_old_arithmetic_high"] = min(j["old_arithmetic_high"] for j in tx)
        data["min_old_arithmetic_pending"] = min(j["old_arithmetic_pending"] for j in tx)
        data["min_tx_before_last_old_output_ps"] = min(j["before_last_old_output_ps"] for j in tx)
    if "carry_read_ps" in result:
        data["required_read_ps"] = result["carry_read_ps"]
    if result["guarded_read_ps"]:
        delay = data.get("required_read_ps")
        if delay not in result["guarded_read_ps"]:
            delay = result["guarded_read_ps"][0]
        data["read_words"] = [int(row["high"], 16) for t in result["read_trials"]
                              if t["delay_ps"] == delay for row in t["reads"]]
    return data


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("variant")
    p.add_argument("dest", type=Path)
    p.add_argument("--period", type=int, default=680)
    p.add_argument("--offset", type=int, default=70)
    p.add_argument("--edge-nm", type=int)
    p.add_argument("--route", type=Path)
    for flag in ("--carry", "--tile", "--placed", "--rebind", "--repacked"):
        p.add_argument(flag, action="store_true")
    p.add_argument("--read", type=int)
    a = p.parse_args()
    d = prepare(a.variant, a.period, carry=a.carry, route=a.route, read=a.read, offset=a.offset,
                tile=a.tile, placed=a.placed, rebind=a.rebind, repacked=a.repacked, edge_nm=a.edge_nm)
    print(json.dumps(summary(check(d, a.dest)), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
