"""Check the weakest extracted TX4 pulse with two initial delay-pair sizes."""

from bisect import bisect_left
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.io import fanout
from surfing.io.boundary import edges, interval, pulse_times
from surfing.layout.deck import remap
from surfing.pulses.chain import spine
from surfing.pulses.sizing import tapered

STEP = 5


def deck(slow_start, step):
    """Keep the same two loaded taps, branches, cells, stimuli and 1 fF rail wires."""
    text, meta = fanout.deck("tt", 4, True, 1000, extracted=True)
    if slow_start:
        regular = remap(spine(2, prefix="p", short=True, wn=0.95))
        slower = remap(tapered(2, prefix="p"))
        if text.count(regular) != 1:
            raise ValueError("missing two-tap chain")
        text = text.replace(regular, slower)
    original = f"tran 5p {meta['stop']}p 0 5p"
    if text.count(original) != 1:
        raise ValueError("unexpected transient command")
    return text.replace(original, f"tran {step}p {meta['stop']}p 0 {step}p"), meta


def peaks(names, pairs, t, tr):
    """Keep weak pulses visible when the half-supply test still passes."""
    measured = []
    for name in names:
        events = []
        for bit, suffix in enumerate(("f", "t")):
            pin = name + suffix
            y = tr[pin]
            crossings = edges(t, y)
            if [b for _, b in crossings] != [1, 0] * pairs[name]["bits"].count(str(bit)):
                raise ValueError(f"wrong pulse count on {pin}")
            for (a, _), (b, _) in zip(crossings[::2], crossings[1::2], strict=True):
                peak = max(y[bisect_left(t, a) : bisect_left(t, b)])
                events.append((a, str(bit), peak, pin))
        events.sort()
        if "".join(x[1] for x in events) != pairs[name]["bits"]:
            raise ValueError(f"wrong output sequence at {name}")
        measured.extend((p, pin, i) for i, (_, _, p, pin) in enumerate(events))
    minimum, pin, wave = min(measured)
    return dict(
        count=len(measured),
        weak=sum(p < 0.9 for p, _, _ in measured),
        min_peak_vdd=round(minimum, 6),
        pin=pin,
        launch=wave,
    )


def measure(slow_start, step, text, meta, t, tr):
    row = dict(
        initial_wn_um=0.8 if slow_start else 0.95,
        step_ps=step,
        deck_sha256=sha256(text.encode()).hexdigest(),
    )
    for index, key in enumerate(("tx", "and")):
        names = [n for n, m in meta["pairs"].items() if m["level"] == index]
        row[key] = peaks(names, meta["pairs"], t, tr)
    row["launch_width_ps"] = interval(
        b - a for pin in meta["pins"][0] for a, b in pulse_times(t, tr[pin], len(fanout.WORDS), pin)
    )
    try:
        row["timing"] = fanout.measure("tt", 1000, meta, t, tr)
    except ValueError as exc:
        row["reject"] = str(exc)
    return row


def run(slow_start, step):
    text, meta = deck(slow_start, step)
    label = f"margin_{int(slow_start)}_{step}"
    t, tr = fanout.simulate("tt", label, text, meta)
    row = measure(slow_start, step, text, meta, t, tr)
    print(label, row["tx"], row["and"], flush=True)
    return row


def report(rows):
    result = fanout.report(rows)
    result["source_sha256"]["io/margin.py"] = sha256(Path(__file__).read_bytes()).hexdigest()
    return result


def main():
    fanout.sweep.fetch_models()
    rows = [run(slow_start, STEP) for slow_start in (False, True)]
    path = fanout.BUILD / "margin.json"
    path.write_text(json.dumps(report(rows), indent=2, allow_nan=False) + "\n")
    print(path)


if __name__ == "__main__":
    main()
