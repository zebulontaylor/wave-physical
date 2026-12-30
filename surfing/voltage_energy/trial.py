"""Measure the generated Weak dot on one uniform TT supply."""

import json
from pathlib import Path
from random import Random
import re

from surfing.boost_power import holdout
from surfing.compile.check import measure
from surfing.compile.emit import design, layout, metadata
from surfing.extracted.run import simulate, stage
from surfing.power_opt.parts import project
from surfing.power_opt.sense import instrument
from surfing.rc_crosscheck import challenge
from surfing.tile.trace import payload_sha256, read_raw

from .current import save

HERE = Path(__file__).resolve().parent
CONTROL = HERE.parent / "compile_energy/evidence"
PILOT = (0, 0xffffffff, 0x0c09e8f3)
SEED = 140025
PERIOD = 1200
HIGH = 600
OFFSET = 115
TARGETS = (None, 511, 512, None, 512, 511)


def dot(w):
    return sum(((w >> k) & 15)*((w >> (k+16)) & 15) for k in range(0, 16, 4))


def previous():
    seen = set(challenge.EXCLUDED)
    words = challenge.words() + holdout.words() + list(PILOT)
    for name in ("weak_dot_train", "weak_dot_test"):
        words += json.loads((CONTROL/f"{name}.json").read_text())["source"]["words"]
    return seen.union(*((w & 65535, w >> 16) for w in words))


def held_words():
    used = previous()
    rng = Random(SEED)
    words = []
    for target in TARGETS:
        while True:
            w = rng.getrandbits(32)
            a, b = w & 65535, w >> 16
            if a != b and a not in used and b not in used and (target is None or dot(w) == target):
                words.append(w)
                used.update((a, b))
                break
    return words


def setting(case, pilot=None):
    if case == "fast":
        return PILOT, 1400, 720, 360, 70, None
    if case == "pilot":
        return PILOT, 1400, PERIOD, HIGH, OFFSET, None
    if case == "control":
        # Center the previously calibrated 1.8 V read in the longer interval.
        ref = json.loads((CONTROL/"weak_dot_train.json").read_text())
        read = ref["read_ps"] + (PERIOD-ref["source"]["period_ps"])//2
        return held_words(), 1800, PERIOD, HIGH, OFFSET, read
    if case == "low":
        if (not pilot or pilot["verdict"] != "pass" or pilot["errors"] or pilot["q"]["fixed"]
                or pilot["supply_v"] != 1.4 or pilot["source"]["period_ps"] != PERIOD
                or pilot["source"]["high_ps"] != HIGH or pilot["data_offset_ps"] != OFFSET
                or pilot["source"]["words"] != list(PILOT)):
            raise ValueError("need a passing, matched 1.4 V pilot")
        a, b = max(pilot["common_q_bands_ps"], key=lambda p: p[1]-p[0])
        read = round((a+b)/2)
        if read != pilot["read_ps"] or read != pilot["q"]["read_ps"]:
            raise ValueError("pilot read changed after calibration")
        return held_words(), 1400, PERIOD, HIGH, OFFSET, read
    raise ValueError(case)


def circuit(graph, words, mv, period, high, offset):
    if type(mv) is not int or not 1400 <= mv <= 1800:
        raise ValueError("expected 1400 to 1800 mV")
    d = layout(design(graph, [(w, dot(w)) for w in words], weak=True, period=period,
                      high_ps=high, offset_ps=offset))
    original = json.loads((CONTROL/"weak_dot_test.json").read_text())
    if metadata(d)["graph_sha256"] != original["graph_sha256"]:
        raise ValueError("expected the compiled Weak TX2 dot")
    # Clock ramps span several continuation lines. Change only amplitude tokens
    # on ideal sources, leaving source times and device parameters untouched.
    d["supply_v"] = mv/1000
    lines = [re.sub(r"(?<!\S)1\.8(?=\s|\)|$)", str(d["supply_v"]), line)
             if line.startswith(("V", "+")) else line for line in d["deck"].splitlines()]
    d["deck"], counts, sensors = instrument("\n".join(lines)+"\n", {})
    return d, counts, sensors


def output_swing(d, time, traces):
    """Measure overshoot on the Weak output inverters, whose rails connect to Vdd and 0."""
    names = [f"{polarity}{node['id']}" for node in d["graph"]["nodes"] for polarity in "tn"]
    limits = {}
    for key, fn in (("min", min), ("max", max)):
        value, pin = fn((fn(traces[p]), p) for p in names)
        limits[key] = dict(pin=pin, volts=round(value, 6), ps=round(time[traces[pin].index(value)], 3))
    return limits


def run(dest, graph, words, mv, period, high, offset, read=None, reuse=False):
    d, counts, sensors = circuit(graph, words, mv, period, high, offset)
    if not reuse:
        stage(d, dest)
        simulate(dest)
        (dest/"trace.raw").rename(dest/"parts.raw")
    current = project(dest)
    if sorted(current) != sensors:
        raise ValueError("missing supply probes")
    diagnostics = {}
    r = measure(d, dest, read, diagnostics)
    original = json.loads((CONTROL/"weak_dot_test.json").read_text())
    if r["includes_sha256"] != original["includes_sha256"] or r["cells"] != original["cells"]:
        raise ValueError("changed TT devices or inventory")
    t, v = read_raw(dest/"trace.raw", d["source"]["stop_ps"])
    r.update(counts=counts, probes_sha256=payload_sha256(dest/"parts.raw"))
    r["joint_low"] = diagnostics.get("driver", {}).get("joint_low")
    r["gate_outputs"] = output_swing(d, t, v)
    save(dest, r, t, v["i(vdd)"], current)
    (dest/"results.json").write_text(json.dumps(r, indent=2, allow_nan=False)+"\n")
    print(dest.name, r["verdict"], r["errors"], r["read_ps"], r["common_q_bands_ps"],
          r["energy_pj"]/len(words), "pJ/launch")
    return r
