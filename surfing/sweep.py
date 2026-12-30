"""Measure a pulse-assisted AND and short cascades in ngspice. Times are in ps."""

from hashlib import sha256
import json
import math
import os
from pathlib import Path
import subprocess
from urllib.request import urlopen


HERE = Path(__file__).resolve().parent
BUILD = HERE.parent / "build/surfing"
REV = "f62031a1be9aefe902d6d54cddd6f59b57627436"
MODELS = f"https://raw.githubusercontent.com/google/skywater-pdk-libs-sky130_fd_pr/{REV}"
CORNERS = ("tt", "ff", "ss")
VDD = 1.8
SLEW, DATA, FAST = 30, 150, 250
PHASE = list(range(-250, 601, 10))
SHIFTS = {"minus": -25, "plus": 25}
STEP = 2


def fetch_models():
    cache = BUILD / "models"
    cache.mkdir(parents=True, exist_ok=True)
    for line in (HERE / "models.sha256").read_text().splitlines():
        digest, name = line.split()
        local = cache / Path(name).name
        if local.exists():
            data = local.read_bytes()
        else:
            with urlopen(f"{MODELS}/{name}", timeout=30) as response:
                data = response.read()
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"unexpected model content in {name}")
        if not local.exists():
            local.write_bytes(data)


def simulate(corner, trial, body, nodes, stop, shift_mv=0, step_ps=STEP):
    """Save the complete deck, log and transient vectors for each experiment."""
    name = f"{corner}_{trial}"
    out = BUILD / f"{name}.dat"
    out.unlink(missing_ok=True)
    # These instance overrides affect only the two data NMOSes of Xand.
    commands = ""
    if shift_mv:
        for i in (1, 2):
            param = f"@m.xand.xn{i}.xfet.msky130_fd_pr__nfet_01v8[delvto]"
            commands += f"alter {param} = {shift_mv/1000}\nprint {param}\n"
    vectors = " ".join(f"v({node})" for node in nodes)
    deck = f"""Surfing {name}
.option scale=1u
.temp 25
.param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0
.include "models/lod.spice"
.include "models/sky130_fd_pr__nfet_01v8__{corner}.corner.spice"
.include "models/sky130_fd_pr__pfet_01v8__{corner}.corner.spice"
.include "models/sky130_fd_pr__nfet_01v8__mismatch.corner.spice"
.include "models/sky130_fd_pr__pfet_01v8__mismatch.corner.spice"
.include "and.spice"
Vdd vdd 0 {VDD}
{body}
.control
set num_threads=1
set wr_singlescale
set numdgt=12
{commands}tran {step_ps}p {stop}p 0 {step_ps}p
wrdata {out.name} {vectors}
quit
.endc
.end
"""
    (BUILD / f"{name}.sp").write_text(deck)
    log = BUILD / f"{name}.log"
    subprocess.run(["ngspice", "-n", "-b", f"{name}.sp", "-o", log.name],
                   cwd=BUILD, stdout=subprocess.DEVNULL, check=True,
                   env={**os.environ, "OPENBLAS_NUM_THREADS": "1"})
    saved = log.read_text()
    if any(s in saved.lower() for s in ("warning", "error", "aborted")):
        raise RuntimeError(f"check simulation diagnostics in {log}")
    if shift_mv:
        applied = [float(row.split()[-1]) for row in saved.splitlines() if "[delvto]" in row]
        if applied != [shift_mv/1000]*2:
            raise RuntimeError(f"failed to apply threshold shifts in {log}")
    traces = [[] for _ in nodes]
    time = []
    with out.open() as f:
        for line in f:
            t, *values = map(float, line.split())
            if not math.isfinite(t) or not all(map(math.isfinite, values)):
                raise ValueError(f"nonfinite sample in {out}")
            time.append(t * 1e12)
            for trace, value in zip(traces, values, strict=True):
                trace.append(value)
    if not time or abs(time[-1] - stop) > 0.001:
        raise ValueError(f"incomplete transient in {out}")
    return time, *traces


def source(name, pins, times, width, levels=None):
    """Trapezoids specified by 50% crossing times and widths."""
    levels = levels if levels is not None else [VDD]*len(times)
    lines = [f"V{name} {pins} PWL(0 0"]
    for t, v in zip(times, levels, strict=True):
        start = t - SLEW/2
        lines.append(f"+ {start}p 0 {start+SLEW}p {v} {start+width}p {v} {start+width+SLEW}p 0")
    return "\n".join(lines) + ")\n"


def pulses(time, volts, expected):
    """Reject extra, missing, runt and incomplete pulses before associating edges."""
    rises, falls = [], []
    peak = 0
    threshold = VDD/2
    for j in range(1, len(time)):
        a, b = volts[j-1], volts[j]
        peak = max(peak, b)
        if (a < threshold) != (b < threshold):
            t = time[j-1] + (threshold - a)*(time[j] - time[j-1])/(b - a)
            if a < threshold:
                rises.append(t)
            else:
                if peak < 0.9*VDD:
                    raise ValueError("runt pulse")
                falls.append(t)
                peak = 0
    if volts[0] >= threshold or len(rises) != expected or len(falls) != expected:
        raise ValueError(f"expected {expected} pulses, found {len(rises)} rises and {len(falls)} falls")
    return rises, [round(f-r, 3) for f, r in zip(falls, rises)]


def isolated(corner, trial="nominal", shift_mv=0):
    # Condition the floating stack midpoint before measuring. Bracket the
    # assisted sequence with two fast-disabled controls to check history.
    phases = [None, None, *PHASE, None]
    data = [2000*i + 800 for i in range(len(phases))]
    fast = [t-p for t, p in zip(data, phases) if p is not None]
    body = "Xand a a fast y vdd surf\nCload y 0 6f\n"
    body += source("a", "a 0", data, DATA) + source("fast", "fast 0", fast, FAST)
    t, a, f, y, g, pre = simulate(corner, trial, body, ["a", "fast", "y", "xand.g", "xand.pre"],
                                 2000*len(data), shift_mv)
    inputs, _ = pulses(t, a, len(data))
    markers, _ = pulses(t, f, len(fast))
    if [round(a-f, 3) for a, f in zip(inputs[2:-1], markers)] != PHASE:
        raise ValueError("input phase mismatch")
    arrivals, widths = pulses(t, y, len(data))
    delays = [round(b-a, 3) for a, b in zip(inputs, arrivals)]
    if min(delays) <= 0 or max(delays) >= 1200 or abs(delays[1]-delays[-1]) > 0.1:
        raise ValueError("misaligned transition or inconsistent controls")
    # Last departure from the reset band, rounded up to the next sample.
    recovery = [0]*len(data)
    for j, stamp in enumerate(t[:-1]):
        if y[j] > 0.1*VDD or min(g[j], pre[j]) < 0.9*VDD:
            i = int(stamp // 2000)
            recovery[i] = t[j+1] - data[i]
    if min(recovery) <= 0 or max(recovery) > 1100:
        raise ValueError("gate did not recover between stimuli")
    return {"unassisted_ps": delays[-1], "initial_ps": delays[0],
            "delay_ps": delays[2:-1], "width_ps": widths[2:-1],
            "recovery_ps": math.ceil(max(recovery)), "min_g_v": round(min(g), 4),
            "max_y_v": round(max(y), 4)}


def operating_point(curve):
    """Choose the same ideal step and two launch phases as the interval model."""
    d = curve["delay_ps"]
    hop = math.sqrt(min(d)*curve["unassisted_ps"])
    i = next(i for i, v in enumerate(d) if v < hop)
    root = PHASE[i-1] + (hop-d[i-1])*(PHASE[i]-PHASE[i-1])/(d[i]-d[i-1])
    return hop, [root, root-hop/2, root+hop/2]


def cascade(corner, curve, percent, step_ps=STEP):
    # Apply the centre launch to condition all six stages. Then compare
    # early and late events one period apart, without restoring the slew.
    hop, launches = operating_point(curve)
    period = 24*hop
    step = hop*percent/100
    starts = [300+i*period for i in range(len(launches))]
    body = source("data", "y0 0", [a+x for a, x in zip(starts, launches)], DATA)
    for j in range(1, 7):
        body += f"Xg{j} y{j-1} y{j-1} f{j} y{j} vdd surf\n"
        body += f"Cl{j} y{j} 0 {1 if j < 6 else 6}f\n"
        if percent:
            body += source(f"f{j}", f"f{j} 0", [a+(j-1)*step for a in starts], FAST)
        else:
            body += f"Vf{j} f{j} 0 0\n"
    t, *signals = simulate(corner, f"cascade_{percent}_{step_ps}ps", body,
                           [f"y{i}" for i in range(7)], math.ceil(4*period), step_ps=step_ps)
    phases, widths = [], []
    for j, signal in enumerate(signals):
        arrivals, pulse_widths = pulses(t, signal, 3)
        if any(not -period/2 < y-a-j*(step or hop) < period/2 for y, a in zip(arrivals, starts)):
            raise ValueError(f"misaligned pulse at stage {j}")
        # Use the nominal reference grid for fast-disabled measurements.
        phases.append([round(y-a-j*(step or hop), 3) for y, a in zip(arrivals[1:], starts[1:])])
        widths.append(pulse_widths[1:])
    return {"hop_ps": round(step, 6), "period_ps": round(period, 6),
            "phase_ps": phases, "width_ps": widths}


def noise(corner, assist):
    # Y is the unasserted rail. A series source injects an additional
    # positive pulse as the other, valid input of the next AND rises.
    mv = list(range(0, 1100, 100))
    fast = [2000*i+300 for i in range(len(mv))]
    times = [t+80 for t in fast]
    body = f"""Xdriver 0 0 fast y vdd surf assist={assist or 0.8}
Cdriver y 0 3f
Xvictim noisy b f2 z vdd surf
Cload z 0 6f
"""
    body += source("fast", "fast 0", fast, FAST) if assist else "Vfast fast 0 0\n"
    body += source("f2", "f2 0", [t+60 for t in fast], FAST)
    body += source("b", "b 0", times, DATA)
    body += source("noise", "noisy y", times, DATA, [n/1000 for n in mv])
    # End partway through a timestep to avoid a vanishing final step.
    t, y, z, g = simulate(corner, f"noise_{assist}", body, ["y", "z", "xvictim.g"], 2000*len(mv)+1)
    peaks = [0]*len(mv)
    for stamp, value, internal in zip(t, z, g):
        if stamp % 2000 < 100 and (value > 0.1*VDD or internal < 0.9*VDD):
            raise ValueError("victim did not recover between noise levels")
        i = min(int(stamp//2000), len(mv)-1)
        peaks[i] = max(peaks[i], value)
    quiet = next(i for i, stamp in enumerate(t) if stamp >= 2000)
    return {"assist_um": assist or 0.8, "enabled": assist is not None,
            "quiet_peak_v": round(max(y[:quiet]), 4),
            "quiet_min_next_g_v": round(min(g[:quiet]), 4),
            "noise_mv": mv, "next_peak_v": [round(v, 4) for v in peaks],
            "first_false_mv": next((n for n, v in zip(mv, peaks) if v >= VDD/2), None)}


def main():
    fetch_models()
    (BUILD / "and.spice").write_bytes((HERE / "and.spice").read_bytes())
    version = subprocess.check_output(["ngspice", "-v"], text=True)
    result = {
        "model": "sky130_fd_pr", "revision": REV,
        "ngspice": next(line.split()[1] for line in version.splitlines() if "ngspice-" in line),
        "source_sha256": {p: sha256((HERE / p).read_bytes()).hexdigest()
                          for p in ("and.spice", "models.sha256", "sweep.py")},
        "supply_v": VDD, "temperature_c": 25, "max_step_ps": STEP,
        "data_width_ps": DATA, "fast_width_ps": FAST, "edge_ps": SLEW,
        "phase_ps": PHASE, "shift_mv": SHIFTS, "curves": {}, "mismatch": {},
    }
    for c in CORNERS:
        curve = result["curves"][c] = isolated(c)
        print(f"{c} unassisted {curve['unassisted_ps']} ps, minimum {min(curve['delay_ps'])} ps",
              flush=True)
        result["mismatch"][c] = {name: isolated(c, name, shift) for name, shift in SHIFTS.items()}
    result["cascade"] = {}
    result["noise"] = {}
    for c, curve in result["curves"].items():
        steps = [0, 100, 105, 110, 115, 120] if c == "ss" else [0, 100]
        result["cascade"][c] = {str(p): cascade(c, curve, p) for p in steps}
        result["noise"][c] = [noise(c, w) for w in (None, 0.42, 0.8, 1.6, 3.2)]
    result["ss_cascade_1ps"] = cascade("ss", result["curves"]["ss"], 100, step_ps=1)
    dest = BUILD / "results.json"
    dest.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(dest)


if __name__ == "__main__":
    main()
