#!/usr/bin/env python3
"""Budget the external drive reference and the five-load receiver on a shifted tile."""

import argparse
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from gate.launch import load, margins
from screen import digest, dump
from trial import read


def budget(name, period):
    folder = ROOT / "build/gate" / name
    route = ROOT / "build/trials" / name / "route/tiledcompact_wave"
    link = ROOT / "build/pareto/route" / name / "receiver/tt.json"
    receiver = read(link)
    if (receiver["trial_sha256"] != digest(route / "trial.json")
            or digest(folder / "routed.v") != digest(route / "routed.v")):
        raise ValueError("receiver and gate export refer to different layouts")
    checks, clocks, capture, uncertainty, coverage = load(folder, "tt")
    first = read(folder / "manifest.json")["launches"][0]
    clocks["root"] = 0
    sources = {}
    for label, reference in (("root", "root"), ("launch_zero", first), ("capture_zero", capture)):
        row = margins(checks, clocks, reference, period, uncertainty, 5, 1000)
        sources[label] = dict(reference=reference, insertion_fs=clocks[reference], **row)
    return dict(trial=name, period_ps=period, corner=receiver["corner"],
                receiver_load_bits=len(receiver["pins"]), receiver_bits_per_input=receiver["receiver_words"],
                receiver_setup_slack_ps=period - receiver["receiver_setup_period_ps"],
                receiver_hold_slack_ps=receiver["receiver_hold_slack_ps"],
                receiver_internal_floor_ps=receiver["receiver_internal_floor_ps"],
                receiver_k=receiver["receiver_k"], clock=receiver["tile_clock"], sources=sources,
                trial_sha256=receiver["trial_sha256"], receiver_sha256=receiver["receiver_sha256"],
                raw_sdf_sha256=coverage["raw_sdf_sha256"], sdf_sha256=coverage["sdf_sha256"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial")
    parser.add_argument("period_ps", type=int)
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*", args.trial):
        parser.error("invalid trial name")
    path = ROOT / "build/pareto/route" / args.trial / "ports.json"
    dump(path, budget(args.trial, args.period_ps))
    print(path)
