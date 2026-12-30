"""Check six coupled launches with no intentional timing-tree capacitors."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_rc.dot import dot_design, measure, simulate, stage
from surfing.padfree.route import remove_pads


def unload(d, stubs):
    """Check the full pad inventory before disconnecting it from a verified SPEF."""
    text = d["deck"]
    copies = 4 if "tx_bits" in d else 1
    expected = 28*copies if stubs else 0
    a = d["annotation"]
    if (a["profile"] != "tight" or not a["coupled"] or
            a["generated_masters"] != 387*copies or
            a["instances"] != 387*copies + expected):
        raise ValueError("expected the generated Tight cells and matching pad footprints")
    masters = {k for k, v in d["generated"]["masters"].items() if v.startswith("pad")}
    values = {}
    for line in text.splitlines():
        if not line.startswith("Cpad"):
            continue
        ident, pin, ground, value = line.lower().split()
        if (ident in values or pin != f"pin_{ident}_a" or
                ground != "0" or not value.endswith("f") or not float(value[:-1]) > 0):
            raise ValueError(f"unexpected routed pad {line}")
        values[ident] = float(value[:-1])
    if len(values) != expected or values.keys() != masters:
        raise ValueError("Cpad elements and physical footprints differ")
    annotation = dict(a, unloaded_pad_proxies=expected, removed_ff=round(sum(values.values()), 6))
    if stubs:
        annotation["padded_deck_sha256"] = sha256(text.encode()).hexdigest()
    return dict(d, deck=remove_pads(text), annotation=annotation)


def qualify(result):
    """Require every transmitter of the new word to beat the first old receiver."""
    rows = result["handoffs"]
    count = len(result["source"]["words"])
    active = result["half_supply"].get("tx", [])
    if (not isinstance(rows, list) or len(rows) != count-1 or len(active) != count-1
            or any(row["tx"]["lead_rx_ps"] <= 0 for row in rows)
            or any(row["old_arithmetic_high"] <= 0 for row in active)):
        result["errors"]["overlap"] = 1
    if result["fixed_read_ps"] not in result["guarded_read_ps"]:
        result["errors"]["fixed_read"] = 1
    if result["errors"]:
        result["verdict"] = "fail"


def summary(result):
    """Keep the limiting measurements and input hashes alongside the verdict."""
    keys = ("annotation", "corner", "supply_v", "temperature_c", "source", "data_offset_ps",
            "ramp_ps", "step_ps", "ngspice", "deck_sha256", "includes_sha256", "samples_sha256",
            "samples", "coverage", "energy_per_launch_pj", "quality", "data_extrema",
            "common_q_bands_ps", "fixed_read_ps", "guarded_read_ps", "errors", "verdict")
    info = {k: result[k] for k in keys}
    for key in ("min_setup_ps", "min_hold_ps"):
        info[key] = result["launch"][key]
    info["fixed_trials"] = [
        {k: row[k] for k in ("delay_ps", "bad_bits", "failure", "reads") if k in row}
        for row in result["read_trials"] if abs(row["delay_ps"]-info["fixed_read_ps"]) in (0, 20)]
    edge = 3*info["source"]["period_ps"]
    if edge != info["fixed_read_ps"]:
        info["three_period_trials"] = [
            {k: row[k] for k in ("delay_ps", "bad_bits", "failure") if k in row}
            for row in result["read_trials"] if abs(row["delay_ps"]-edge) in (0, 20)]
    rows = result["handoffs"]
    if isinstance(rows, list):
        info["handoffs"] = [
            dict(new_launch=r["new_launch"], tx_lead_ps=r["tx"]["lead_rx_ps"],
                 product_lead_ps=r["products"]["lead_rx_ps"],
                 products_before_first_rx=r["products"]["before_first_rx"],
                 products_before_last_rx=r["products"]["before_last_rx"])
            for r in rows]
    else:
        info["handoffs"] = rows
    for key in ("tx", "products"):
        info[f"old_arithmetic_during_{key}"] = [
            row["old_arithmetic_high"] for row in result["half_supply"].get(key, [])]
    if "shared_inputs" in result:
        info["shared_inputs"] = result["shared_inputs"]
    if result["errors"]:
        info["first"] = {k: v for k, v in result["audit_at_2t"]["first"].items() if k != "q"}
    return info


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("dest", type=Path)
    p.add_argument("--route", type=Path, required=True)
    p.add_argument("--stubs", action="store_true", help="keep a padded route's wires and footprints")
    p.add_argument("--period", type=int, required=True)
    p.add_argument("--read", type=int, required=True, help="fixed center delay in ps")
    p.add_argument("--corner", choices=("tt", "ff", "ss"), default="tt")
    p.add_argument("--measure-only", action="store_true")
    args = p.parse_args()
    if args.read <= 20 or args.read % 10:
        p.error("choose a read delay above 20 ps on a 10 ps grid")
    d = unload(dot_design(args.route, args.period, 70, (), coupled=True, corner=args.corner),
               args.stubs)
    # The compact checker uses this key to test all three delays, even when
    # the common Q window moves away from the fixed read.
    d["carry_read_ps"] = args.read
    if not args.measure_only:
        stage(d, args.dest)
        print(args.dest, d["annotation"], flush=True)
        simulate(args.dest)
    result = measure(d, args.dest)
    result["fixed_read_ps"] = result.pop("carry_read_ps")
    qualify(result)
    for name, data in (("results", result), ("summary", summary(result))):
        (args.dest / f"{name}.json").write_text(json.dumps(data, indent=2, allow_nan=False)+"\n")
    print(result["verdict"], result["errors"], result["common_q_bands_ps"])
    return int(result["verdict"] != "pass")


if __name__ == "__main__":
    raise SystemExit(main())
