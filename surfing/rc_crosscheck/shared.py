"""Check one read phase across both 680 ps stimuli and both extractions."""

from argparse import ArgumentParser
import json
from math import ceil, floor
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.rc_crosscheck.compare import BUILD, HERE, digest, distributed, sources
from surfing.rc_crosscheck.measure import alias_signals, alternate
from surfing.tile.trace import payload_sha256, read_raw


def centers(lo, hi):
    """Candidate centers with 20 ps of sampled band on each side."""
    return range(10*ceil((lo+20)/10), 10*floor((hi-20)/10)+1, 10)


def report(distributed_root, flat_root):
    refs = {}
    for trial, name in (("tt680", "folded_flat"), ("carry680", "folded_carry_flat")):
        source = sources("folded")[0].with_name(f"routed_{trial}.json")
        for folder, path in ((distributed_root/("routed_"+trial), source),
                             (flat_root/f"folded_{trial}_flat", HERE/f"tt680/{name}.json")):
            refs[folder] = (trial, json.loads(path.read_text()))
    bands = [r["common_q_bands_ps"] for _, r in refs.values()]
    if any(len(b) != 1 for b in bands):
        raise ValueError("expected one sampled interval per run")
    low, high = max(b[0][0] for b in bands), min(b[0][1] for b in bands)
    candidates = centers(low, high)
    good = set(candidates)
    checks = {}
    route = BUILD/"compact_route/dot4_folded"
    graph = json.loads((route/"graph.json").read_text())
    for folder, (trial, ref) in refs.items():
        raw = folder/"trace.raw"
        if payload_sha256(raw) != ref["samples_sha256"] or digest(folder/"run.sp") != ref["deck_sha256"]:
            raise ValueError(f"changed deck or trace in {folder}")
        d = distributed(route, trial)
        src = d["source"]
        if src != ref["source"]:
            raise ValueError("different stimulus")
        roots = [src["rise_ps"]+i*src["period_ps"] for i in range(len(src["words"]))]
        time, signals = read_raw(raw, src["stop_ps"])
        signals.pop("i(vdd)")
        if ref["annotation"].get("view") == "flat":
            signals = alias_signals(graph, signals)
        passed = [c for c in candidates if alternate(d, time, signals, roots, c)["alternate_guarded"]]
        good.intersection_update(passed)
        other = {k:v for k, v in ref["errors"].items() if k != "fixed_read"}
        if other:
            good.clear()
        checks[folder.name] = dict(samples_sha256=ref["samples_sha256"],
                                   errors_except_fixed_read=other, guarded_centers_ps=passed)
    margins = {c:round(min(c-low, high-c)-20, 3) for c in sorted(good)}
    return dict(common_band_ps=[low, high], guard_ps=20, checks=checks,
                shared_centers_ps=sorted(good), residual_margin_ps=margins,
                largest_margin_center_ps=max(margins, key=margins.get, default=None))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("distributed_root", type=Path)
    parser.add_argument("flat_root", type=Path)
    args = parser.parse_args()
    print(json.dumps(report(args.distributed_root, args.flat_root), indent=2, allow_nan=False))
