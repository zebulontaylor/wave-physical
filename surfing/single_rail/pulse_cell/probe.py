"""Check the pulse relay with post-evaluation data changes and capacitive loads."""

from argparse import ArgumentParser
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from surfing import sweep
from surfing.tile.trace import edges

PERIOD = 820
WORDS = (1, 0, 0, 1)
LOADS = (5, 10, 15)
FAST = 520
E = 200
ADVANCE = 50
VDD = 1.8
START = [200+i*PERIOD for i in range(len(WORDS))]


def data():
    """Toggle D 80 ps after E falls and restore the next bit before evaluation."""
    lines = [f"Vd d 0 PWL(0 {VDD}"]
    level = 1
    for i, bit in enumerate(WORDS):
        for when, value in ((START[i]-100, bit), (START[i]+ADVANCE+E+80, 1-bit)):
            if value != level:
                lines.append(f"+ {when-15}p {level*VDD} {when+15}p {value*VDD}")
                level = value
    return "\n".join(lines) + ")"


def deck(load):
    """Include the pinned TT models and measure source currents at the pins."""
    fast = sweep.source("fast", "fast 0", START, FAST)
    evaluate = sweep.source("e", "e 0", [t+ADVANCE for t in START], E)
    return f"""Single-rail pulse relay with {load} fF at X
.option scale=1u
.temp 25
.param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0
.include "models/lod.spice"
.include "models/sky130_fd_pr__nfet_01v8__tt.corner.spice"
.include "models/sky130_fd_pr__pfet_01v8__tt.corner.spice"
.include "models/sky130_fd_pr__nfet_01v8__mismatch.corner.spice"
.include "models/sky130_fd_pr__pfet_01v8__mismatch.corner.spice"
.include "pulse_relay.spice"
Vdd vdd 0 {VDD}
{data()}
{fast}
{evaluate}
Xrelay d e fast x vdd pulse_relay
Cload x 0 {load}f
.control
set num_threads=1
set wr_singlescale
set numdgt=12
tran 2p {5*PERIOD}p 0 2p
wrdata {load}.dat v(x) i(vd) i(ve) i(vfast)
quit
.endc
.end
"""


def effective_capacitance(time, current, rise):
    """Integrate the source current through the 30 ps input ramp. Return fF."""
    # At ideal PWL breakpoints ngspice samples both sides of the slope change.
    first, last = rise-15, rise+15
    charge = 0
    for i, t in enumerate(time[:-1]):
        if first-1e-6 <= t < last-1e-6:
            charge -= (current[i]+current[i+1])*(time[i+1]-t)/2
    return round(charge*1000/VDD, 4)


def measure(path):
    rows = [list(map(float, line.split())) for line in path.read_text().splitlines()]
    if not all(math.isfinite(v) for row in rows for v in row):
        raise ValueError(f"Nonfinite sample in {path}")
    seconds, x, d, e, fast = zip(*rows, strict=True)
    time = [t*1e12 for t in seconds]
    if abs(time[-1]-5*PERIOD) > .001:
        raise ValueError(f"Incomplete transient in {path}")
    pulses = {}
    for fraction in (.1, .2, .5, .8, .9):
        trace = edges(time, x, fraction*VDD)
        if any(len(trace[k]) != sum(WORDS) for k in ("rise_ps", "fall_ps")):
            raise ValueError(f"Unexpected {fraction:.0%} crossings in {path}")
        pulses[fraction] = trace
    result = []
    for i, start in enumerate(START):
        slot = [v for t, v in zip(time, x, strict=True) if start-15 <= t < start+PERIOD-15]
        if WORDS[i]:
            index = sum(WORDS[:i])
            rise = pulses[.5]["rise_ps"][index] - (start+ADVANCE)
            reset = pulses[.5]["fall_ps"][index] - (start+FAST)
            ready = pulses[.9]["rise_ps"][index] - (start+ADVANCE)
            low = pulses[.1]["fall_ps"][index] - (start+FAST)
            if not 0 < rise <= ready < FAST-ADVANCE or not 0 < reset <= low < PERIOD-FAST-15:
                raise ValueError(f"Incomplete pulse in slot {i} of {path}")
            rise_slew = pulses[.8]["rise_ps"][index] - pulses[.2]["rise_ps"][index]
            fall_slew = pulses[.2]["fall_ps"][index] - pulses[.8]["fall_ps"][index]
            result.append(dict(rise_ps=round(rise, 3), reset_ps=round(reset, 3),
                               ready_ps=round(ready, 3), low_ps=round(low, 3),
                               rise_slew_ps=round(rise_slew, 3), fall_slew_ps=round(fall_slew, 3),
                               peak_v=round(max(slot), 5)))
        else:
            if max(slot) >= .1*VDD:
                raise ValueError(f"Zero output exceeded 10% in slot {i} of {path}")
            result.append(dict(peak_v=round(max(slot), 5)))
    pins = {
        "D": [effective_capacitance(time, d, START[i]+ADVANCE+E+80) for i in (1, 2)],
        "E": [effective_capacitance(time, e, start+ADVANCE) for start in START],
        "FAST": [effective_capacitance(time, fast, start) for start in START],
    }
    return dict(slots=result, pin_ramp_ff=pins)


def probe(dest):
    dest.mkdir(parents=True, exist_ok=False)
    (dest / "models").symlink_to(sweep.BUILD / "models")
    cell = HERE / "pulse_relay.spice"
    (dest / cell.name).symlink_to(cell)
    results = {}
    for load in LOADS:
        source = dest / f"{load}.sp"
        source.write_text(deck(load))
        log = dest / f"{load}.log"
        with log.open("w") as out:
            subprocess.run(["ngspice", "-n", "-b", source.name], cwd=dest, check=True,
                           stdout=out, stderr=subprocess.STDOUT,
                           env={**os.environ, "OPENBLAS_NUM_THREADS": "1"})
        if any(s in log.read_text().lower() for s in ("warning", "error", "aborted")):
            raise RuntimeError(f"Check {log}")
        results[load] = measure(dest / f"{load}.dat")
        print(load, results[load])
    report = dict(period_ps=PERIOD, fast_width_ps=FAST, eval_width_ps=E, fast_lead_ps=ADVANCE,
                  words=WORDS, loads_ff=results, cell_sha256=sha256(cell.read_bytes()).hexdigest())
    (dest / "probe.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    probe(parser.parse_args().dest.resolve())

