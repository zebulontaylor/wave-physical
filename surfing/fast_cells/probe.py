"""Measure the extracted static cells beside the weak cells on ideal pulses."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing import sweep
from surfing.tile.trace import edges, widths

WORDS = ("00", "01", "11", "10", "11", "00", "11", "10")
SKEW = (0, 40, 40, 40, -40, 0, 0, -40)
PERIOD = 720
RISING = [200 + PERIOD*i for i in range(len(WORDS))]
LOADS = (6, 12, 20)


def circuit():
    lines = ['.include "weak.spice"', '.include "static.spice"']
    for i, pin in enumerate("ab"):
        for bit, suffix in enumerate("ft"):
            times = [t + i*skew for word, t, skew in zip(WORDS, RISING, SKEW, strict=True)
                     if int(word[i]) == bit]
            lines.append(sweep.source(pin+suffix, pin+suffix+" 0", times, 250))
    lines.append(sweep.source("fast", "fast 0", [t-10 for t in RISING], 290))
    outputs = []
    for master in ("sbuf", "sbuf_static", "sand", "sand_static"):
        inputs = "at af" if master.startswith("sbuf") else "at af bt bf"
        if not master.endswith("_static"):
            inputs += " fast"
        for load in LOADS:
            name = f"{master}_{load}"
            lines.append(f"X{name} {inputs} {name}t {name}f vdd {master}")
            for suffix in "tf":
                pin = name + suffix
                lines.append(f"C{pin} {pin} 0 {load}f")
                outputs.append(pin)
    return "\n".join(lines), outputs


def measure(name, time, samples):
    """Reference the rise to the last true or first false input needed."""
    trace = edges(time, samples, sweep.VDD/2)
    if len(trace["rise_ps"]) != len(trace["fall_ps"]):
        raise ValueError(f"{name} did not return low")
    expected = []
    for word, start, skew in zip(WORDS, RISING, SKEW, strict=True):
        a, b = map(int, word)
        relay = name.startswith("sbuf")
        bit = a if relay else a & b
        if bit != int(name.endswith("t")):
            continue
        if relay or (a == 0 and b == 1):
            ref = start
        elif a == 1 and b == 0:
            ref = start + skew
        else:
            ref = start + (max(0, skew) if bit else min(0, skew))
        expected.append(ref)
    delay = [round(t-ref, 3) for t, ref in zip(trace["rise_ps"], expected, strict=True)]
    if not all(0 < d < PERIOD/2 for d in delay):
        raise ValueError(f"Unexpected output timing on {name}")
    if min(trace["peak_v"]) < .9*sweep.VDD:
        raise ValueError(f"Runt pulse on {name}")
    # Require a spacer before the earliest possible next input edge.
    stop = RISING[0] + min(SKEW) - sweep.SLEW / 2
    for t, v in zip(time, samples, strict=True):
        if stop-10 <= t % PERIOD <= stop and v > .1*sweep.VDD:
            raise ValueError(f"{name} failed to reset before the next word")
    return dict(delay_ps=delay, width_ps=widths(trace), peak_v=trace["peak_v"])


def chain():
    """Drive the first relay with ideal ramps and let the next three see its slew."""
    lines = ['.include "static.spice"', sweep.source("t", "dt 0", [200], 250),
             sweep.source("f", "df 0", [920], 250)]
    pins = []
    inputs = "dt df"
    for stage in range(4):
        outputs = [f"y{stage}t", f"y{stage}f"]
        lines.append(f"X{stage} {inputs} {' '.join(outputs)} vdd sbuf_static")
        lines.extend(f"C{pin} {pin} 0 6f" for pin in outputs)
        pins.extend(outputs)
        inputs = " ".join(outputs)
    time, *traces = sweep.simulate("tt", "chain", "\n".join(lines), pins, 3*PERIOD)
    result = {}
    for i, rail in enumerate("tf"):
        rise, width = 200+PERIOD*i, 250
        stages = []
        for values in traces[i::2]:
            trace = edges(time, values, sweep.VDD/2)
            arrival, = trace["rise_ps"]
            high, = widths(trace)
            peak, = trace["peak_v"]
            if peak < .9*sweep.VDD or not 0 < arrival-rise < PERIOD/2:
                raise ValueError(f"Bad {rail} pulse in stage {len(stages)+1}")
            stages.append(dict(delay_ps=round(arrival-rise, 3), width_ps=high, peak_v=peak,
                               change_ps=round(high-width, 3)))
            rise, width = arrival, high
        result[rail] = stages
    return result


def probe(dest):
    dest.mkdir(parents=True, exist_ok=False)
    (dest / "models").symlink_to(sweep.BUILD / "models")
    files = (HERE / "static.spice", HERE.parent / "boost_power/weak.spice",
             HERE.parent / "and.spice", HERE.parent / "models.sha256")
    for path in files:
        (dest / path.name).symlink_to(path)
    original = sweep.BUILD
    try:
        sweep.BUILD = dest
        body, outputs = circuit()
        time, *traces = sweep.simulate("tt", "static", body, outputs, PERIOD*len(WORDS))
        gates = {name: measure(name, time, trace) for name, trace in zip(outputs, traces, strict=True)}
        report = dict(
            sha256={path.name: sha256(path.read_bytes()).hexdigest() for path in files},
            words=WORDS, skew_ps=SKEW, period_ps=PERIOD, loads_ff=LOADS,
            gates=gates, chain_6ff=chain(),
        )
    finally:
        sweep.BUILD = original
    (dest / "probe.json").write_text(json.dumps(report, indent=2) + "\n")
    for name, row in gates.items():
        delay = row["delay_ps"]
        width = row["width_ps"]
        print(f"{name:17s} {min(delay):6.2f}–{max(delay):6.2f} ps delay "
              f"{min(width):6.2f}–{max(width):6.2f} ps high")
    for rail, stages in report["chain_6ff"].items():
        print(f"{rail} pulse change per relay (ps)", [stage["change_ps"] for stage in stages])


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    probe(parser.parse_args().dest.resolve())
