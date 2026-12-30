"""Inject one extra pulse in series with the quiet majority rail before a buffer."""

from bisect import bisect_left
import json

from match import BUILD, CORNERS, HOPS, caps, cell, pulse, source, stage, sweep, transient

AMPLITUDES = list(range(0, 101, 10))


def noise(corner, sized):
    c, hop = CORNERS[corner], HOPS[corner]
    slot = 6*c.width
    launches = [j*slot+c.width for j in range(len(AMPLITUDES))]
    # An all-zero input fires yf. Add the error on yt just as the receiver
    # starts its assist pulse. Keep both input capacitances in the circuit.
    fault = ["Vfault noisy yt PWL(0 0"]
    for t, percent in zip(launches, AMPLITUDES, strict=True):
        start = t + hop - c.slew/2
        volts = c.volts*percent/100
        fault.append(f"+ {start}p 0 {start+c.slew}p {volts} "
                     f"{start+c.width}p {volts} {start+c.width+c.slew}p 0")
    fault[-1] += ")"
    body = [source("af", [(t, c.width) for t in launches], c), "Vat at 0 0",
            source("fast", [(t-round(c.fast/4), c.fast) for t in launches], c),
            source("sink", [(t+hop, c.fast) for t in launches], c),
            cell(sized, "dut", "smaj", "aaa", "fast", "y"), *caps("y", 1), *fault,
            "Xsink noisy yf sink rt rf vdd sbuf", *caps("r", 6)]
    signals = ["yt", "yf", "noisy", "rt", "rf"]
    time, volts = transient(corner, sized, "noise", body, signals, slot*len(launches)+1)
    trials = []
    for j, percent in enumerate(AMPLITUDES):
        start = bisect_left(time, j*slot)
        stop = bisect_left(time, (j+1)*slot)
        v = {p:x[start:stop] for p, x in volts.items()}
        t = time[start:stop]
        runts = {}
        pulse(t, v, "y", False, c.volts, runts)
        if max(v["rt"]) < .5*c.volts:
            pulse(t, v, "r", False, c.volts, runts)
        if runts or any(abs(x[-1]) > .1*c.volts for x in v.values()):
            raise ValueError(f"bad active pulse or reset at {percent}%")
        trials.append(dict(inject_percent=percent, input_peak_v=round(max(v["noisy"]), 5),
                           response_peak_v=round(max(v["rt"]), 5),
                           false_event=max(v["rt"]) >= .5*c.volts))
    return trials


def main():
    sweep.fetch_models()
    for corner in CORNERS:
        stage(BUILD/corner, corner)
        for sized in (False, True):
            variant = "sized" if sized else "base"
            trials = noise(corner, sized)
            first = next((r["inject_percent"] for r in trials if r["false_event"]), None)
            print(corner, variant, first, flush=True)
            dest = BUILD/corner/f"{variant}_noise.json"
            dest.write_text(json.dumps(trials, indent=2, allow_nan=False)+"\n")


if __name__ == "__main__":
    main()
