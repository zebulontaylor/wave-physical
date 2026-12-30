"""Gate only the assist spine of a compiled TT block. External time keeps running."""

from argparse import ArgumentParser
from bisect import bisect_left, bisect_right
import gzip
from hashlib import sha256
import json
from math import fsum
import os
from pathlib import Path
import re
from struct import iter_unpack
import subprocess

from surfing.compile import check, emit
from surfing.compile_energy.profile import alternate
from surfing.extracted.check import tx_holds
from surfing.extracted.run import stage
from surfing.matched_power.energy import save_current
from surfing.power_opt import parts
from surfing.readout import liberty, registered
from surfing.reference import hd
from surfing.sweep import source
from surfing.tile.trace import edges, payload_sha256, read_raw

HERE = Path(__file__).resolve().parent
BASE = HERE.parents[2]/"wave-eda/build/surf_lower"
LEF = HERE.parent/"boost_power/weak.lef"
PERIOD, HIGH, READ = 720, 360, 1577
SCHEDULES = {"dense": ([0, 1, 2, 3, 4, 5], 6), "quarter": ([0, 4, 8, 12], 16),
             "restart": ([1, 2, 4, 5, 9, 10], 12)}


def stimulus(schedule):
    rows = emit.vectors(BASE/"add8_wave.hex")
    slots, count = SCHEDULES[schedule]
    sequence = [rows[j] for j in (3, 4, 2, 1)] if schedule == "quarter" else rows
    active = dict(zip(slots, sequence, strict=True))
    return [active.get(i, (0, 0)) for i in range(count)], slots


def design(graph, words, slots, gated, *, lef=LEF, setup=500):
    """The clock named clk is an unloaded audit reference. Only root drives the gate."""
    if not 15 < setup < PERIOD-15:
        raise ValueError("enable ramp must lie between clock centers")
    if (len(slots) < 2 or slots != sorted(set(slots)) or slots[0] < 0 or slots[-1] >= len(words)
            or any(w != 0 for i, (w, _) in enumerate(words) if i not in slots)):
        raise ValueError("expected sorted valid slots with zero inputs on idle cycles")
    d = alternate(graph, words, lef) if lef else emit.layout(emit.design(graph, words))
    if d["source"]["period_ps"] != PERIOD or "input_bits" in graph:
        raise ValueError("expected a single transmitter per input at TT720")
    times = [d["source"]["rise_ps"] + i*PERIOD for i in range(len(words))]
    launched = slots if gated else list(range(len(words)))
    roots = [times[i] for i in launched]
    d["source"]["words"] = [words[i][0] for i in launched]
    d["expected"] = [words[i][1] for i in launched]
    d.update(active_slots=slots, roots=["gclk"], all_roots=times, gated=gated, setup=setup,
             launch_roots=roots, slot_words=[w for w, _ in words])
    raw = source("clk", "clk 0", times, PERIOD/2)
    if d["deck"].count(raw) != 1:
        raise ValueError("unexpected root")
    # Keep every data ramp, every Q load and the full drain from the unmodified deck.
    body = d["deck"].replace(raw, "@CLOCK@")
    body = re.sub(r"\bclk\b", "gclk", body)
    lines = [source("clk", "clk 0", roots, PERIOD/2), ".save v(clk) i(vmon_root)"]
    if gated:
        enabled = [int(i in slots) for i in range(len(words))]
        values = [f"0 {1.8*enabled[0]}"]
        for j, (a, b) in enumerate(zip(enabled, enabled[1:]), 1):
            if a != b:
                start = times[j]-setup-15
                values += [f"{start}p {1.8*a}", f"{start+30}p {1.8*b}"]
        enable = "PWL(" + " ".join(values) + ")" if len(values) > 1 else str(1.8*enabled[0])
        lines.extend([source("mon_root", "root 0", times, PERIOD/2),
                      "Vmon_valid valid 0 " + enable,
                      '.include "hd.spice"', '.include "latch.spice"',
                      "Vmon_gate vdd gatev 0",
                      "Xen valid root 0 0 gatev gatev lat dlxtn_1",
                      "Xnand root lat 0 0 gatev gatev neg nand2_1",
                      "Xdrive neg 0 0 gatev gatev gclk clkinv_2",
                      "Clat lat 0 1f", "Cneg neg 0 1f", "Cgclk gclk 0 1f",
                      ".save v(root) v(valid) v(lat) i(vmon_valid) i(vmon_gate)"])
    else:
        lines.append(source("mon_root", "gclk 0", times, PERIOD/2))
    d["deck"] = body.replace("@CLOCK@", "\n".join(lines))
    return d


def simulate(d, dest):
    stage(d, dest)
    if d["gated"]:
        hd.stage(dest, "tt")
        (dest/"latch.spice").write_text(registered.routed.launch.latch())
    with (dest/"run.log").open("w") as f:
        subprocess.run(["ngspice", "-n", "-b", "-r", "parts.raw", "run.sp"], cwd=dest,
                       env={**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"},
                       stdout=f, stderr=subprocess.STDOUT, check=True)


def band(t, v, a, b, bit):
    """Contiguous time at a valid voltage on both sides of [a, b]."""
    left, right = bisect_left(t, a)-1, bisect_right(t, b)
    valid = (lambda x: x >= 1.62) if bit else (lambda x: x <= .18)
    if left < 0 or right >= len(t) or not all(map(valid, v[left:right+1])):
        return -1, -1
    while left and valid(v[left-1]):
        left -= 1
    while right+1 < len(t) and valid(v[right+1]):
        right += 1
    return a-t[left], t[right]-b


def inputs(d, t, s, roots):
    """Use actual data changes, including transitions into and out of idle slots."""
    errors, margins = {}, []
    for i in d["graph"]["inputs"]:
        pin = f"d{i}"
        pulse = edges(t, s[f"f{i}"], .18)
        bits = [w >> i & 1 for w in d["source"]["words"]]
        if len(pulse["rise_ps"]) != len(bits) or len(pulse["fall_ps"]) != len(bits):
            errors[pin] = "wrong launch count"
            continue
        if tx_holds(t, s[pin], pulse, bits, 1.8) is not None:
            errors[pin] = "invalid D during transmit"
        for a, b, bit in zip(pulse["rise_ps"], pulse["fall_ps"], bits, strict=True):
            margins.append(band(t, s[pin], a, b, bit))
        data = [w >> i & 1 for w in d["slot_words"]]
        for root, bit in zip(d["all_roots"], data, strict=True):
            if min(band(t, s[pin], root + 90, root + PERIOD, bit)) < 0:
                errors[pin] = "wrong operand or idle value"
    return dict(failures=errors, min_setup_ps=round(min(x for x, _ in margins), 3),
                min_hold_ps=round(min(x for _, x in margins), 3))


def control(d, t, s):
    src, roots = d["all_roots"], d["launch_roots"]
    gate = edges(t, s["gclk"], .9)
    if len(gate["rise_ps"]) != len(roots) or len(gate["fall_ps"]) != len(roots):
        raise ValueError("missing or extra clock pulses")
    delays = [a-r for a, r in zip(gate["rise_ps"], roots, strict=True)]
    falls = [a-r-HIGH for a, r in zip(gate["fall_ps"], roots, strict=True)]
    if min(*delays, *falls) < 0 or max(*delays, *falls) >= PERIOD-HIGH:
        raise ValueError("clock passed through wrong slot")
    result = dict(pulses=len(roots), rise_ps=[round(min(delays), 3), round(max(delays), 3)],
                  fall_ps=[round(min(falls), 3), round(max(falls), 3)])
    if d["gated"]:
        root = edges(t, s["root"], .9)
        if root["rise_ps"] != src or root["fall_ps"] != [r+HIGH for r in src]:
            raise ValueError("CPU clock stopped")
        sample = [(r, int(i in d["active_slots"])) for i, r in enumerate(src)]
        setup = min(band(t, s["valid"], r, r, b)[0] for r, b in sample)
        hold = min(band(t, s["valid"], r, r, b)[1] for r, b in sample)
        latch = [band(t, s["lat"], r-15, r+HIGH+15, b) for r, b in sample]
        # Ideal 30 ps ramps have 18 ps 20–80% slew. Use the next Liberty grid point.
        limits = liberty.constraints("dlxtn_1", 20, 20, 20)
        slack = dict(setup=setup-limits["setup"]-26, hold=hold-limits["hold"]-26,
                     low=min(src[0], PERIOD-HIGH)-limits["low"]-26,
                     stable=min(min(pair) for pair in latch))
        result["enable_lead_ps"] = d["setup"]
        result["latch_rise_offset_ps"] = [round(x - root, 3) for x, root in
                                  zip(edges(t, s["lat"], .9)["rise_ps"],
                                      [r for i, (r, b) in enumerate(sample)
                                       if i and b and not sample[i-1][1]], strict=True)]
        result["slack_ps"] = {k: round(v, 3) for k, v in slack.items()}
    return result


def measure(d, work):
    log = (work/"run.log").read_text().lower()
    rows = re.findall(r"no\. of data rows\s*:\s*(\d+)", log)
    if len(rows) != 1 or any(bad in log for bad in ("warning", "abort", "error")):
        raise ValueError(f"check {work/'run.log'}")
    if (work/"run.sp").read_text() != d["deck"]:
        raise ValueError("different gate deck")
    for name, model in d["cell_files"].items():
        if (work/name).read_text() != model:
            raise ValueError("changed library")
    probes = parts.project(work)
    t, s = read_raw(work/"trace.raw", d["source"]["stop_ps"])
    if len(t) != int(rows[0]):
        raise ValueError("truncated samples")
    ctrl = control(d, t, s)
    amps = s.pop("i(vdd)")
    result = check.audit(d, t, s, READ, roots=d["launch_roots"], input_check=inputs)
    row = {k: result[k] for k in ("verdict", "errors", "coverage", "inputs_at_half_supply",
                                  "launch", "quality", "q")}
    if result["errors"]:
        row["first"] = result["first"]
    if d["gated"] and min(ctrl["slack_ps"].values()) < 0:
        row["verdict"] = "fail"
        row["errors"]["unsafe_gate"] = 1

    def energy(i, v):
        x = [-a*b for a, b in zip(i, v, strict=True)]
        return round(sum((b-a)*(c+e)/2 for a, b, c, e in zip(t, t[1:], x, x[1:])), 6)

    vdd = energy(amps, [1.8]*len(t))
    count = len(d["active_slots"])
    with (work/"parts.raw").open("rb") as stream:
        version = re.search(rb"ngspice-[\d.]+", stream.read(256))[0].decode()
    row.update(graph_sha256=emit.metadata(d)["graph_sha256"], source=d["source"],
               deck_sha256=sha256(d["deck"].encode()).hexdigest(),
               includes_sha256={p.name: hd.digest(p) for p in sorted(work.glob("*.spice"))},
               ngspice=version, corner=d["corner"], supply_v=d["supply_v"],
               step_ps=d["step_ps"], temperature_c=d["temperature_c"],
               samples_sha256=payload_sha256(work/"parts.raw"), samples=len(t),
               active_slots=d["active_slots"], slots=len(d["slot_words"]), control=ctrl,
               gated=d["gated"], vdd_pj=vdd, useful_pj=round(vdd/count, 6),
               peak_mw=round(-1800*min(amps), 6), mean_mw=round(1000*vdd/t[-1], 6),
               gate_pj=energy(probes["gate"], [-1.8]*len(t)) if d["gated"] else 0,
               clock_port_pj=energy(probes["root"], s["root" if d["gated"] else "gclk"]),
               enable_port_pj=energy(probes["valid"], s["valid"]) if d["gated"] else 0)
    (work/"results.json").write_text(json.dumps(row, indent=2, allow_nan=False)+"\n")
    return row


def verify(folder, runs):
    """Recheck the signed VDD integrals and which slots reached the receivers."""
    models = registered.verify("registered-dot")["includes_sha256"]
    baseline = json.loads((HERE/"weak.json").read_bytes())["train"]["360"]
    for key, row in runs.items():
        schedule, mode = key.split("_")
        slots, count = SCHEDULES[schedule]
        n = len(slots) if row["gated"] else count
        gate = row["control"]
        if (row["active_slots"] != slots or row["slots"] != count or gate["pulses"] != n
                or row["graph_sha256"] != baseline["graph_sha256"]
                or row["source"]["period_ps"] != PERIOD or row["q"]["read_ps"] != READ
                or min(row["q"]["margin_ps"]) < 20 or row["launch"]["failures"]
                or len(row["q"]["samples"]) != n
                or mode != ("gate"+str(gate["enable_lead_ps"]) if row["gated"] else "direct")):
            raise ValueError(f"inconsistent clock or read in {key}")
        want = dict(baseline["includes_sha256"])
        if row["gated"]:
            want.update({k: models[k] for k in ("hd.spice", "latch.spice")})
        if row["includes_sha256"] != want:
            raise ValueError(f"different cell models in {key}")
        for family in row["quality"].values():
            if (family["observed_rises"] != n*family["groups"] or family["incomplete_groups"]
                    or family["min_peak"]["volts"] < 1.62 or family["max_reset"]["volts"] >= .18):
                raise ValueError(f"bad pulse group in {key}")
        for word, sample in zip(row["source"]["words"], row["q"]["samples"], strict=True):
            result = (word & 255) + (word >> 8)
            if sample["bad_bits"] or int(sample["high"], 16) != result or int(sample["unknown"], 16):
                raise ValueError(f"wrong sum in {key}")
        if mode == "gate240":
            if row["verdict"] != "fail" or gate["slack_ps"]["stable"] >= 0:
                raise ValueError("expected the late-enable rejection")
        elif (row["verdict"] != "pass" or row["errors"]
              or row["gated"] and min(gate["slack_ps"].values()) < 0):
            raise ValueError(f"failed electrical check in {key}")
        if "iv_sha256" in row:
            data = gzip.decompress((folder/f"{key}.iv.gz").read_bytes())
            time, current = zip(*iter_unpack("<dd", data))
            total = -1.8*fsum((b-a)*(x+y)/2 for a, b, x, y in
                              zip(time, time[1:], current, current[1:]))
            if (sha256(data).hexdigest() != row["iv_sha256"] or len(time) != row["samples"]
                    or time[0] != 0 or abs(time[-1]-row["source"]["stop_ps"]) > .001
                    or any(not 0 < b-a <= 5.001 for a, b in zip(time, time[1:]))
                    or round(total, 6) != row["vdd_pj"] or round(-1800*min(current), 6) != row["peak_mw"]
                    or round(row["vdd_pj"]/len(slots), 6) != row["useful_pj"]
                    or round(1000*row["vdd_pj"]/time[-1], 6) != row["mean_mw"]):
                raise ValueError(f"bad current in {key}")
    for schedule in ("dense", "quarter"):
        direct, gated = (runs[schedule+"_"+mode] for mode in ("direct", "gate500"))
        slots = gated["active_slots"]
        if (gated["source"]["words"] != [direct["source"]["words"][i] for i in slots]
                or any(w and i not in slots for i, w in enumerate(direct["source"]["words"]))
                or direct["source"]["stop_ps"] != gated["source"]["stop_ps"]
                or not all("iv_sha256" in r for r in (direct, gated))):
            raise ValueError("different active operands, time window or missing currents")


def bench(schedule, gated, out, reuse=False, setup=500):
    d = design(json.loads((BASE/"opt/add8_wave.json").read_bytes()), *stimulus(schedule), gated,
               setup=setup)
    work = out/(schedule + (f"_gate{setup}" if gated else "_direct"))
    if not reuse:
        simulate(d, work)
    return measure(d, work)


def archive(out):
    """Remeasure a completed suite and preserve currents for each matched pair."""
    runs = {}
    for key in ("dense_direct", "dense_gate500", "quarter_direct", "quarter_gate240",
                "quarter_gate500", "restart_gate500"):
        schedule, mode = key.split("_")
        setup = int(mode[4:]) if mode.startswith("gate") else 500
        row = bench(schedule, mode != "direct", out, True, setup)
        if schedule != "restart" and mode != "gate240":
            t, s = read_raw(out/key/"trace.raw", row["source"]["stop_ps"])
            row["iv_sha256"] = save_current(out/f"{key}.iv.gz", t, s["i(vdd)"])
        runs[key] = row
    verify(out, runs)
    (out/"idle.json").write_text(json.dumps(runs, indent=2, allow_nan=False)+"\n")


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("schedule", choices=[*SCHEDULES, "archive"])
    p.add_argument("out", type=Path)
    p.add_argument("--gate", action="store_true")
    p.add_argument("--setup", type=int, default=500)
    p.add_argument("--reuse", action="store_true")
    args = p.parse_args()
    if args.schedule == "archive":
        archive(args.out)
        raise SystemExit(0)
    row = bench(args.schedule, args.gate, args.out, args.reuse, args.setup)
    print(row["verdict"], row["errors"], row["control"], row["launch"], row["useful_pj"])
    raise SystemExit(int(row["verdict"] != "pass"))
