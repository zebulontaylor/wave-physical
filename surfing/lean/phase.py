"""Measure phase contraction, pulse recovery and supply charge in a relay chain."""

from argparse import ArgumentParser
from bisect import bisect_left, bisect_right
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.cells.characterize import CORNERS, source
from surfing.lean import family
from surfing.pulses.chain import spine
from surfing.tile import run
from surfing.tile.trace import edges, events, payload_sha256, read_raw

DEPTH = 5
PERIOD = 480
BITS = [0, 1, 1, 0, 0, 1]
STOP = (len(BITS)+4)*PERIOD
VDD = 1.8
MODES = ("on", "boost_off", "tap_off")


def instrument(profile, mode):
    """Sense the two recharge currents with series 0.1 Ω probes."""
    if mode not in MODES:
        raise ValueError(mode)
    full = family.cells(**family.PROFILES[profile])["dual.spice"]
    buf = full[full.index(".subckt sbuf"):].split(".ends", 1)[0]
    output = []
    found = []
    for line in buf.splitlines():
        parts = line.split()
        if line.startswith("M") and parts[2] == "fast":
            if mode == "tap_off" or mode == "boost_off" and "nfet" in parts[5]:
                parts[2] = "0"
            if "pfet" in parts[5]:
                device, g = sorted([parts[1], parts[3]])
                if g != "vdd" or device not in ("gt", "gf"):
                    raise ValueError(line)
                port = device[1]
                found.append(port)
                output.append(f"Rs{port} vdd r{port} 0.1")
                parts[1 if parts[1] == "vdd" else 3] = f"r{port}"
            line = " ".join(parts)
        output.append(line)
    if sorted(found) != ["f", "t"]:
        raise ValueError("Expected two recharge PMOS in an extracted buffer")
    return "\n".join([*output, ".ends", ""])


def deck(shift, load, skew):
    """Set the first input center to root + skew + shift in ps."""
    c = CORNERS["tt"]
    times = [(i+1)*PERIOD for i in range(len(BITS))]
    lines = ["Five extracted lean relays and a loaded timing spine",
             ".option scale=1u klu", f".temp {c.temp}",
             ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
             '.include "models.spice"', '.include "and.spice"', '.include "buf.spice"',
             '.include "chain.spice"', f"Vdd vdd 0 {VDD}",
             family.sweep.source("clk", "clk 0", times, PERIOD/2, [VDD]*len(BITS)),
             spine(DEPTH, loads=[1]*DEPTH, wn=.95)]
    for bit, rail in enumerate("ft"):
        arrivals = [(t+skew+shift, c.width) for j,t in enumerate(times) if BITS[j] == bit]
        lines.append(source(f"a0{rail}", arrivals, c))
    probes = ["clk", "a0t", "a0f"]
    for i in range(DEPTH):
        lines.append(f"Xb{i} a{i}t a{i}f f{i} a{i+1}t a{i+1}f vdd sbuf")
        probes.append(f"f{i}")
        lines.append(f".nodeset v(xb{i}.gt)={VDD} v(xb{i}.gf)={VDD} "
                     f"v(a{i+1}t)=0 v(a{i+1}f)=0 v(f{i})=0")
        for rail in "tf":
            pin = f"a{i+1}{rail}"
            lines.append(f"C{pin} {pin} 0 {load}f")
            probes.extend([pin, f"xb{i}.g{rail}", f"xb{i}.r{rail}"])
    lines += [".save i(vdd) "+" ".join(f"v({n})" for n in probes), ".control",
              "set num_threads=1", f"tran 1p {STOP}p 0 1p", "write trace.raw all",
              "quit", ".endc", ".end", ""]
    return "\n".join(lines)


def pulse_metrics(t, v, index):
    pair = [f"a{index}{rail}" for rail in "tf"]
    tr = {pin:edges(t, v[pin], VDD/2) for pin in pair}
    pulses = events(pair, tr)
    valid = [p[2] for p in pulses] == BITS
    row = dict(level=index, decoded=valid, observed=[p[2] for p in pulses],
               max_v=round(max(max(v[pin]) for pin in pair), 5),
               min_v=round(min(min(v[pin]) for pin in pair), 5), rise_ps=[p[0] for p in pulses],
               width_ps=[p[1] for p in pulses])
    if not valid:
        return row | dict(passed=False)
    low, high, quiet, charged = [], [], [], []
    previous = 0
    for time, width, bit in pulses:
        start, end = bisect_left(t, time), bisect_right(t, time+width)
        low.append(min((max(v[pin][j] for pin in pair) for j in range(previous,start)),
                       default=VDD))
        high.append(max(v[pair[1-bit]][start:end]))
        quiet.append(max(v[pair[bit]][start:end]))
        if index:
            charged.append(max((min(v[f"xb{index-1}.g{r}"][j] for r in "tf")
                                for j in range(previous,start)), default=0))
        previous = end
    low.append(max(v[pin][-1] for pin in pair))
    if index:
        charged.append(min(v[f"xb{index-1}.g{r}"][-1] for r in "tf"))
    ok = (max(low) < .1*VDD and min(high) >= .9*VDD and max(quiet) < .5*VDD
          and min(charged, default=VDD) >= .9*VDD)
    return row | dict(passed=ok, max_low_v=round(max(low),5), min_peak_v=round(min(high),5),
                      max_quiet_v=round(max(quiet),5),
                      min_precharge_v=round(min(charged),5) if index else None)


def energy(t, v, mode):
    def average(currents):
        return round(VDD*sum((b-a)*(x+y)/2 for a,b,x,y in
                             zip(t,t[1:],currents,currents[1:]))/len(BITS),7)
    charge = [0.0]*len(t)
    overlap = [0.0]*len(t)
    for i in range(DEPTH):
        for rail in "tf":
            for j,sample in enumerate(v[f"xb{i}.r{rail}"]):
                current = (VDD-sample)/.1
                charge[j] += current
                if v[f"a{i}{rail}"][j] > VDD/2 and (mode == "tap_off" or v[f"f{i}"][j] < VDD/2):
                    overlap[j] += max(0.0,current)
    return dict(total_pj=average([-x for x in v["i(vdd)"]]),
                precharge_pj=average(charge), overlap_pj=average(overlap),
                max_overlap_ma=round(max(overlap)*1000,5))


def run_case(folder, profile, mode, shift, load=6, skew=90):
    family.stage(folder, "tt")
    (folder/"chain.spice").write_bytes((family.SURF/"pulses/chain.spice").read_bytes())
    (folder/"buf.spice").write_text(instrument(profile, mode))
    (folder/"run.sp").write_text(deck(shift, load, skew))
    run.simulate(folder)
    t, v = read_raw(folder/"trace.raw", STOP)
    taps = [edges(t, v[f"f{i}"], VDD/2) for i in range(DEPTH)]
    if any(len(tap["rise_ps"]) != len(BITS) or len(tap["fall_ps"]) != len(BITS)
           or min(tap["peak_v"]) < .9*VDD for tap in taps):
        raise ValueError("Timing pulse lost")
    levels = [pulse_metrics(t,v,i) for i in range(DEPTH+1)]
    return dict(mode=mode, shift_ps=shift, levels=levels, passed=all(x["passed"] for x in levels),
                energy_per_launch=energy(t,v,mode), taps=taps,
                deck_sha256=sha256((folder/"run.sp").read_bytes()).hexdigest(),
                includes_sha256={p.name:sha256(p.read_bytes()).hexdigest()
                                 for p in sorted(folder.glob("*.spice"))},
                samples_sha256=payload_sha256(folder/"trace.raw"))


def residual(early, late):
    """Pair corresponding rising edges without comparing pulses lost in either run."""
    def magnitudes(a, b):
        return [round(abs(x-y),3) for x,y in zip(a["rise_ps"], b["rise_ps"], strict=True)]

    shifts = [magnitudes(a,b) if a["decoded"] and b["decoded"] else None
              for a,b in zip(early["levels"], late["levels"], strict=True)]
    tap_shift = [magnitudes(a,b) for a,b in zip(early["taps"], late["taps"], strict=True)]
    return dict(data_shift_ps=shifts, tap_shift_ps=tap_shift)


def study(profile, load, skew):
    family.sweep.fetch_models()
    report = dict(profile=profile, clock_period_ps=PERIOD, input_center_ps=skew,
                  load_ff=load, bits=BITS, depth=DEPTH, step_ps=1, results={})
    folder = family.BUILD/"phase"
    for mode in MODES:
        trials = [run_case(folder, profile, mode, shift, load, skew)
                  for shift in (-30, 0, 30)]
        limits = residual(trials[0], trials[-1])
        report["results"][mode] = dict(trials=trials, **limits)
        print(mode, "passed", [t["passed"] for t in trials],
              "max shift at each level", [max(x) if x else None for x in limits["data_shift_ps"]])
    return report


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("profile", choices=[name for name in family.PROFILES if name.endswith("_gds")])
    p.add_argument("--load", type=int, default=6)
    p.add_argument("--skew", type=int, default=90)
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    result = study(args.profile, args.load, args.skew)
    out = args.out or family.BUILD/f"phase_{args.profile}.json"
    out.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n")


if __name__ == "__main__":
    main()
