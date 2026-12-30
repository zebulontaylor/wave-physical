"""Generate carry transitions and compare sampled dual-rail recovery across routes."""

from argparse import ArgumentParser
from bisect import bisect_left, bisect_right
import json
from pathlib import Path
from random import Random

from surfing.tile.trace import edges, events, payload_sha256, read_raw
from surfing.wires.report import digest


def carries(bits, pairs, seed):
    """Alternate complementary operands with a carry from bit zero to the MSB."""
    if bits < 1 or not 1 <= pairs <= 1 << (bits-1):
        raise ValueError("need a positive operand width and enough distinct odd operands")
    mask = (1 << bits)-1
    for a in Random(seed).sample(range(1,mask+1,2), pairs):
        for b in (mask-a, mask-a+1):
            yield a | (b << bits), a+b


def recoveries(time, volts, supply, pins, launches):
    """Use raw sample values strictly between adjacent 50% pulses."""
    traces = {pin:edges(time, volts[pin], .5*supply) for pin in pins}
    pulses = events(pins, traces)
    if len(pulses) != launches:
        raise ValueError("pulse count does not match launches")
    records = []
    for i, ((t,width,bit), (rise,_,other)) in enumerate(zip(pulses, pulses[1:])):
        span = range(bisect_right(time,t+width), bisect_left(time,rise))
        if not span:
            raise ValueError("no sampled gap between pulses")
        pair = [(max(volts[a][k] for a in pins),k) for k in span]
        best, k = min(pair)
        records.append(dict(after_launch=i, bits=[bit,other], gap_ps=round(rise-t-width,3),
                            sample_ps=round(time[k],6), pin_v=[round(volts[a][k],7) for a in pins],
                            joint_low_v=round(best,7), samples_below_limit=sum(v < .1*supply for v,_ in pair)))
    return dict(pins=pins, transitions=records, worst_v=max(r["joint_low_v"] for r in records))


def compare(base, trial, targets):
    """Read two already measured runs with identical hardware, stimulus and models."""
    matches = ("source", "expected", "includes_sha256", "graph_sha256", "step_ps", "corner",
               "supply_v", "temperature_c", "data_offset_ps", "cells", "ngspice")
    result, prior = {}, None
    for side, folder in (("control",base),("guided",trial)):
        saved = json.loads((folder/"results.json").read_text())
        if not saved["annotation"]["coupled"]:
            raise ValueError("expected explicit wire coupling")
        check = {k:saved[k] for k in matches}
        for k in ("graph_sha256", "ideal_deck_sha256"):
            check["physical_"+k] = saved["annotation"][k]
        if prior is not None and check != prior:
            raise ValueError("different stimulus, logic, placement or models")
        prior = check
        raw = folder/"trace.raw"
        if digest(folder/"run.sp") != saved["deck_sha256"] or payload_sha256(raw) != saved["samples_sha256"]:
            raise ValueError("changed deck or waveform")
        time, volts = read_raw(raw,saved["source"]["stop_ps"])
        if len(time) != saved["samples"]:
            raise ValueError("transient sample count mismatch")
        count = len(saved["source"]["words"])
        probes = [recoveries(time, volts, saved["supply_v"], p, count) for p in targets]
        result[side] = dict(verdict=saved["verdict"], errors=saved["errors"],
                            samples_sha256=saved["samples_sha256"], deck_sha256=saved["deck_sha256"],
                            spef_sha256=saved["annotation"]["spef_sha256"],
                            pj_per_launch=round(saved["energy_pj"]/count,6),
                            recovery=probes, worst=saved["data_extrema"]["highest_trough"])
    return result


def main():
    p = ArgumentParser(description=__doc__)
    subs = p.add_subparsers(dest="command", required=True)
    carry = subs.add_parser("carry")
    carry.add_argument("--bits", type=int, default=8)
    carry.add_argument("--pairs", type=int, default=8)
    carry.add_argument("--seed", type=int, default=5)
    sample = subs.add_parser("compare")
    sample.add_argument("base", type=Path)
    sample.add_argument("trial", type=Path)
    sample.add_argument("--pins", nargs=2, action="append", required=True)
    args = p.parse_args()
    if args.command == "carry":
        for word, total in carries(args.bits, args.pairs, args.seed):
            print(f"{word:0{(2*args.bits+3)//4}x} {total:0{(args.bits+4)//4}x}")
    else:
        print(json.dumps(compare(args.base, args.trial, args.pins), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
