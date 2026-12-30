"""Stress both input orders of a final adder XOR driven by a live XOR and buffer."""

from bisect import bisect_left
from collections import defaultdict
from itertools import product
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fitted.fit import BUILD, SURF, digest, key, write
from fitted.measure import CORNERS, edges, simulate, source, stage, sweep
from fitted.verify import add2, pulses, spine


def probes():
    # Reverse the two input orders without changing their expected parity.
    for delay, early, shift in product((50,100), ("x","c"), (0,*range(70,181,10))):
        for word in (1, 0):
            yield delay, early, shift, word


def circuit(corner):
    c = CORNERS[corner]
    trials = list(probes())
    slot = 7*c.width
    clocks = [j*slot+3*c.width for j in range(len(trials))]
    signals = defaultdict(list)
    for clock,(delay,early,shift,word) in zip(clocks,trials,strict=True):
        for bit,arg in enumerate("abc"):
            ahead = (arg == "c") == (early == "c")
            t = clock + round((delay - shift*ahead)*c.width/180)
            signals[arg+("t" if word>>bit&1 else "f")].append((t,c.width))
    lines = ['.include "../../../../surfing/io/io.spice"',
             f"Vclear clear 0 PWL(0 {c.volts} 100p {c.volts} 130p 0)",
             add2.pwl("clk", clocks, c.volts, slot/2), spine(2,loads=[2,1])]
    lines += [source(a+r, signals[a+r], c) for a in "abc" for r in "tf"]
    lines += ["Xx at af bt bf f0 xt xf vdd sxor", "Xc ct cf f0 dt df vdd sbuf",
              "Xs xt xf dt df f1 yt yf vdd sxor", "Xq yt yf clear q vdd surf_rx", "Cq q 0 6f"]
    names = ["q","f0","f1"]
    for arg in "xdy":
        for r in "tf":
            names.append(arg+r)
            lines.append(f"C{arg}{r} {arg}{r} 0 {3 if arg=='y' else 1}f")
    return slot, trials, simulate(corner,"limit",lines,names,slot*len(trials)+1)


def measure(corner):
    voltage = CORNERS[corner].volts
    slot,trials,(time,data) = circuit(corner)
    x,d,fast = [pulses(time,data,pair,voltage,len(trials))
                for pair in (["xt","xf"],["dt","df"],["f1"])]
    output = defaultdict(list)
    for bit,rail in enumerate(("yf","yt")):
        wave = edges(time,data[rail],voltage/2)
        for t,end,peak in zip(wave["rise_ps"],wave["fall_ps"],wave["peak_v"],strict=True):
            output[int(t//slot)].append((bit,t,end,peak/voltage))
    rows = []
    for i,(delay,early,shift,word) in enumerate(trials):
        a,b = x[i],d[i]
        if a[2] != str(word) or b[2] != "0":
            raise ValueError(f"unexpected first-stage rail at {i}")
        start = max(a[0],b[0])
        overlap = min(a[0]+a[1],b[0]+b[1])-start
        events = output[i]
        ok = len(events) == 1 and events[0][0] == word and events[0][3] >= .9
        sample = data["q"][bisect_left(time, (i+1)*slot)-1]/voltage
        stored = sample >= .9 if word else sample <= .1
        rows.append(dict(delay=delay, early=early, shift=shift, word=word, active=ok,
                         stored=stored, q_fraction=round(sample,4),
                         peak_fraction=round(max(e[3] for e in events),4) if events else None,
                         phase_ps=round(start-fast[i][0],3), overlap_ps=round(overlap,3)))
    return rows


def summarize(corner):
    path = BUILD / corner / "limit.json"
    data = json.loads(path.read_text())
    table = json.loads((SURF / f"cells/{corner}.json").read_text())
    guards = {key(r):r["min_overlap_ps"] for r in table["cells"]}
    for row,trial in zip(data,probes(),strict=True):
        if (row["delay"],row["early"],row["shift"],row["word"]) != trial:
            raise ValueError(f"mismatched stress case at {trial}")
        row["guard_ps"] = guards["sxor",str(row["word"])+"0",1]
        row["screen"] = row["overlap_ps"] >= row["guard_ps"]
    result = dict(launches=len(data), valid=sum(r["active"] for r in data),
                  wrong_q=sum(not r["stored"] for r in data),
                  accepted_bad_pulse=sum(r["screen"] and not r["active"] for r in data),
                  rejected_good_pulse=sum(not r["screen"] and r["active"] for r in data))
    groups = []
    for delay,early in product((50,100),("x","c")):
        part = [r for r in data if r["delay"] == delay and r["early"] == early]
        groups.append(dict(delay=delay,early=early,
                           min_valid=min((r for r in part if r["active"]),
                                         key=lambda r:r["overlap_ps"],default=None),
                           max_invalid=max((r for r in part if not r["active"]),
                                           key=lambda r:r["overlap_ps"],default=None)))
    result["limits"] = groups
    return result


if __name__ == "__main__":
    if sys.argv[1:] == ["report"]:
        sources = ("fitted/limit.py", "fitted/measure.py", "fitted/verify.py", "io/io.spice",
                   "cells/dual.spice", "and.spice", "pulses/chain.py", "pulses/chain.spice")
        write(BUILD/"limits.json", dict(corners={c:summarize(c) for c in CORNERS},
                                        source_sha256={p:digest(SURF/p) for p in sources}))
    else:
        sweep.fetch_models()
        for corner in sys.argv[1:] or CORNERS:
            stage(BUILD/corner,corner)
            write(BUILD/corner/"limit.json", measure(corner))
            print(corner, summarize(corner), flush=True)
