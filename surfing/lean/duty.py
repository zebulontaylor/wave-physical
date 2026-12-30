"""Probe root pulse widths on the spine serving a weak TT440 timing leaf."""

from argparse import ArgumentParser
from bisect import bisect_left, bisect_right
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from surfing.lean import connected, family
from surfing.tile.trace import edges, payload_sha256, read_raw, widths

PROFILE = "inset_gds"
REFERENCE = "cut2_inset_gds_tt_440_d70"
PINS = tuple(range(520, 528))


def widen(d, high_ps):
    """Move only the falling edges of the root, keeping all six launches fixed."""
    source, vdd = d["source"], d["supply_v"]
    p = source["period_ps"]
    times = [source["rise_ps"]+j*p for j in range(len(source["words"]))]
    def stimulus(width):
        return family.sweep.source("clk", "clk 0", times, width, [vdd]*len(times))
    baseline = stimulus(p/2)
    if d["deck"].count(baseline) != 1 or not 30 < high_ps < p-30:
        raise ValueError("Invalid root schedule")
    return dict(d, deck=d["deck"].replace(baseline, stimulus(high_ps)), high_ps=high_ps)


def inputs():
    """Replay each input within 20 mV at the sampled points, including quiet-rail bumps."""
    report = json.loads((family.HERE/"traces"/f"{REFERENCE}.json").read_bytes())
    path = family.BUILD/REFERENCE/"trace.raw"
    if payload_sha256(path) != report["samples_sha256"]:
        raise ValueError("Changed baseline samples")
    t, v = read_raw(path, report["source"]["stop_ps"])
    d = connected.circuit("cut2",440)
    active = {i for n in d["graph"]["nodes"] if n["id"] in PINS for i in n["args"]}
    waveforms = {}
    for i in sorted(active):
        for name in (f"t{i}", f"n{i}"):
            values = v[name]
            used = {0,len(t)-1}
            pending = [(0,len(t)-1)]
            while pending:
                a,b = pending.pop()
                if b-a < 2:
                    continue
                slope = (values[b]-values[a])/(t[b]-t[a])
                error, mid = max((abs(values[j]-values[a]-(t[j]-t[a])*slope),j)
                                 for j in range(a+1,b))
                if error > .019:
                    used.add(mid)
                    pending.extend([(a,mid),(mid,b)])
            waveforms[name] = [[round(t[k],4),round(values[k],5)] for k in sorted(used)]
    return dict(source=REFERENCE, samples_sha256=report["samples_sha256"], signals=waveforms)


def probe(stimulus, width, wn):
    from surfing.trim.chain import apply_trim
    d = widen(connected.circuit("cut2",440), width)
    if wn != 1.15:
        d = apply_trim(d, f"w{wn}")
    deck = d["deck"]
    # Keep all twelve trees on the first spine, including wires, branches and pads.
    text = deck[:deck.index("Vclear")]+deck[deck.index("Xb0_neg0"):deck.index("Xb1_neg0")]
    saved = ["clk", *d["pins"]["spines"][0]]
    for level in d["pins"]["leaves"]:
        for pin in level[:len(level)//4]:
            saved.append(pin)
            i = int(pin[1:])
            if i in PINS:
                cell = next(l for l in deck.splitlines() if l.startswith(f"Xg{i} "))
                text += f"{cell}\nCt{i} t{i} 0 11f\nCn{i} n{i} 0 11f\n"
            else:
                text += f"Cload{pin} {pin} 0 7f\n"
    for pin, waveform in stimulus["signals"].items():
        text += f"V{pin} {pin} 0 "+("PWL("+"".join(f"\n+ {t}p {x}" for t,x in waveform)+")"
                                    if waveform else "0")+"\n"
    text += "".join(f".save v({pin})\n" for pin in saved)
    text += deck[deck.index(".control"):]
    return dict(d, deck=text)


def measure(stimulus, width, wn, folder):
    d = probe(stimulus, width, wn)
    connected.simulate(d, PROFILE, folder, False)
    time, signals = read_raw(folder/"trace.raw", d["source"]["stop_ps"])
    marks = {key:edges(time, v, .9) for key,v in signals.items()}
    worst, top_gap = (3,""), (-1,"")
    for pin, trace in marks.items():
        if len(trace["rise_ps"]) != 6 or len(trace["fall_ps"]) != 6:
            raise ValueError(f"Missing pulse on {pin}")
        worst = min(worst,(min(trace["peak_v"]),pin))
        for a,b in zip(trace["fall_ps"],trace["rise_ps"][1:]):
            value = min(signals[pin][bisect_right(time,a):bisect_left(time,b)])
            top_gap = max(top_gap,(value,pin))
    final = [marks[n] for n in d["pins"]["leaves"][-1][:2]]
    return dict(high_ps=width, drive_um=wn, weak_leaf=marks["f520"], min_peak_v=worst,
                worst_gap_v=[round(top_gap[0],6),top_gap[1]],
                last_leaf_min_width_ps=min(min(widths(row)) for row in final),
                deck_sha256=sha256(d["deck"].encode()).hexdigest(),
                samples_sha256=payload_sha256(folder/"trace.raw"))


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, default=family.BUILD/"duty.json")
    p.add_argument("--stimulus", type=Path, help="reuse the saved input waveforms")
    args = p.parse_args()
    stimulus = json.loads(args.stimulus.read_bytes())["stimulus"] if args.stimulus else inputs()
    rows = []
    for width in (220,240,255):
        for wn in (1.15,.95):
            r = measure(stimulus,width,wn,family.BUILD/"duty")
            print(width, wn, r["min_peak_v"], r["worst_gap_v"],
                  min(r["weak_leaf"]["peak_v"]), r["last_leaf_min_width_ps"], flush=True)
            rows.append(r)
    args.out.write_text(json.dumps(dict(stimulus=stimulus, trials=rows),indent=2,
                                   allow_nan=False)+"\n")


if __name__ == "__main__":
    main()
