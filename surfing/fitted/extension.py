"""Measure the delay penalty of a late majority input or an extra driver load."""

from collections import defaultdict
from itertools import product
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fitted.measure import ARITY, BUILD, CORNERS, load_gate, simulate, source, stage, sweep
from fitted.verify import pulses
from fitted.fit import write


def sweep_gate(corner, op, extra):
    c = CORNERS[corner]
    majority = op == "smaj"
    pins = "abc"[:ARITY[op]]
    nloads = 2 if majority else 1
    lags = (0,10,20,30,40,50,60,80) if majority else (0,)
    widths = (100,) if majority else (70,100,120)
    cases = list(product((-110,-70,-30,10),lags,widths))
    signals = defaultdict(list)
    for j,(phase,lag,width) in enumerate(cases):
        t = (6*j+2)*c.width
        for pin in pins:
            start = t+round(lag*c.width/180) if pin == "c" else t
            signals[pin].append((start,round(width*c.width/100)))
        tap = t+round((70-phase)*c.width/180)
        signals["fast"].append((tap,c.fast))
        signals["driver"].append((t+round(20*c.width/180),c.fast))
        signals["sink"].append((tap+round(80*c.width/180),c.fast))
    body = [source(name,seq,c) for name,seq in signals.items()]
    for pin in pins:
        body.append(f"X{pin} {pin} 0 driver {pin}t {pin}f vdd sbuf")
        body.extend(f"C{pin}{r} {pin}{r} 0 1f" for r in "tf")
        if extra:
            body.extend(load_gate("dummy"+pin,pin,"fast"))
    names = [p+r for p in pins for r in "tf"]
    body.extend([f"Xgate {' '.join(names)} fast yt yf vdd {op}","Cyt yt 0 1f","Cyf yf 0 1f"])
    for k in range(nloads):
        body.extend(load_gate(f"z{k}","y","sink"))
    time, values = simulate(corner,f"extra_{op}_{extra}",body,names+["yt","yf","fast"],6*c.width*len(cases)+1)
    wave = {p:pulses(time,values,[p+"t",p+"f"],c.volts,len(cases)) for p in pins+"y"}
    fast = pulses(time,values,["fast"],c.volts,len(cases))
    rows = []
    for j,(phase,lag,width) in enumerate(cases):
        args = [wave[p][j] for p in pins]
        out = wave["y"][j]
        if any(a[2] != "1" for a in args) or int(out[2]) != (op != "sxor"):
            raise ValueError(f"wrong rail at {op} {corner} {j}")
        rows.append(dict(op=op,extra=extra,phase=phase,lag=lag,width=width,
                         inputs=args,tap=fast[j][0],out=out))
    return rows


if __name__ == "__main__":
    sweep.fetch_models()
    for corner in sys.argv[1:] or CORNERS:
        stage(BUILD/corner,corner)
        rows = []
        for op, extra in [("smaj",1), ("sbuf",0), ("sbuf",1), ("sxor",0), ("sxor",1)]:
            print(corner,op,extra,flush=True)
            rows.extend(sweep_gate(corner,op,extra))
        write(BUILD/corner/"extra.json",rows)
