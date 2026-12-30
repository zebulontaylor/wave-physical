"""Compare a tap-gated relay with the original dual-rail buffer in a pulsed adder."""

import argparse
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
sys.path.insert(0, str(SURF.parent))
from surfing.area import count, estimate
from surfing.arithmetic import add2
from surfing.layout.deck import shared as extracted_devices
from surfing.tile import shared, trace
from surfing.tile.measure import check_pair, check_q, span
from surfing.tile.shifts import BRANCHES

BUILD = add2.sweep.BUILD / "pseudo"
LINKS = 7
STAGES = add2.stages(LINKS)
SOURCES = (*add2.DEPENDENCIES, "pseudo/relay.spice", "layout/deck.py",
           "layout/relay.spice", "pseudo/run.py", "tile/measure.py",
           "tile/shifts.py", "area/count.py", "area/estimate.py", "area/hd.json")
# These traces exercise the pulse rejection and observation-window checks.
REJECTED = {"tt_psbuf_late": "ax: expected 4 pulses, found 3",
            "tt_sbuf_late": "no common result window",
            "ss_sbuf_stress_25": "f0: runt at launch 0",
            "ss_psbuf_stress_25": "f0: runt at launch 0"}


@dataclass(frozen=True)
class Trial:
    corner: str
    relay: str
    mode: str = "ports"
    data_mv: int = 0
    critical: bool = True
    period: int = 0

    @property
    def key(self):
        name = f"{self.corner}_{self.relay}_{self.mode}"
        if self.data_mv:
            name += f"_{self.data_mv}"
        if not self.critical:
            name += "_off"
        if self.period:
            name += f"_{self.period}"
        return name

    def args(self):
        period, delta, _ = add2.LINKS[self.corner]
        args = dict(add2.SETTINGS[self.corner], name=self.key, corner=self.corner,
                    links=LINKS, period=self.period or period, shared=True, tap_options={"wn": 1.4})
        if self.mode == "phase":
            args.update(words=[7]*4, shifts=[0, -delta, delta, 0])
        elif self.mode in ("ports", "extracted"):
            args.update(words=add2.WORDS, boundary=True, delay=0, width=0)
        elif self.mode in ("stress", "driver"):
            args.update(words=[0, 15, 1, 5, 3], boundary=True, delay=0, width=0)
        elif self.mode == "rate":
            args.update(words=[0, 15, 7, 7, 0])
        elif self.mode == "late":
            args.update(words=[7]*4, shifts=[0, 200, 0, 0])
        else:
            raise ValueError(self.mode)
        return args


def overrides(mv, ports):
    """Offset evaluation NMOS thresholds against the timing inverter pair |Vt|."""
    if not mv:
        return {}
    shifts = {}
    for row in STAGES:
        for gate, op, *_ in row:
            for pair in BRANCHES[op]:
                for fet in ("top", "bot"):
                    shifts[f"@m.x{gate}.x{pair}.x{fet}.mfet[delvto]"] = mv / 1000
    for i in range(len(STAGES) + int(ports) + 2):
        for inv in (f"fneg{i}", f"fclk{i+1}"):
            for channel, offset in (("n", -mv), ("p", mv)):
                shifts[f"@m.x{inv}.x{channel}.mfet[delvto]"] = offset / 1000
    return shifts


def deck(trial):
    """Keep the timing chain and all relay taps active in the critical-path control."""
    if trial.relay not in ("sbuf", "psbuf"):
        raise ValueError(trial.relay)
    args = trial.args()
    body, stop = add2.deck(**args)
    ports = args.get("boundary", False)
    shifts = overrides(trial.data_mv, ports)
    if trial.mode == "driver":
        launch = "Xf0 clk fneg1 f0 vdd surf_tap wn=2.4"
        if body.count(launch) != 1:
            raise ValueError("expected a single short launch tap")
        body = body.replace(launch, launch.replace("2.4", "3.2"))
    if trial.relay == "psbuf":
        body = body.replace(" vdd sbuf\n", " vdd psbuf\n")
        relay = '.include "../../../surfing/pseudo/relay.spice"'
        if trial.mode == "extracted":
            if shifts:
                raise ValueError("extracted fingers need individual threshold overrides")
            relay = extracted_devices((SURF/"layout/relay.spice").read_text())
        body = body.replace("Vdd vdd", relay+"\nVdd vdd")
    if not trial.critical:
        for level, row in enumerate(STAGES, int(ports)):
            for out, op, *_ in row:
                if op != "sbuf":
                    tap = f"f{level}"
                    pin = f" {tap} {out}t {out}f vdd {op}\n"
                    if body.count(pin) != 1:
                        raise ValueError(f"expected one tap on {out}")
                    body = body.replace(pin, f" 0 {out}t {out}f vdd {op}\nCpad{out} {tap} 0 3f\n")
    commands = "".join(f"alter {k} = {v}\nprint {k}\n" for k, v in shifts.items())
    body = body.replace("\n.control", "\n.save i(vdd)\n.control")
    body = body.replace("\ntran ", f"\n{commands}tran ")
    return body, stop, shifts


def inventory(relay):
    sources = [p for p in add2.DEPENDENCIES if p.endswith(".spice")] + ["pseudo/relay.spice"]
    lib = count.Library((SURF / p).read_text() for p in sources)
    body = deck(Trial("tt", relay))[0]
    cells, caps = count.inventory(body, lib)
    groups = estimate.cost_groups(cells, {})
    pad = estimate.pad_cost(caps["spine_pad"])
    return dict(relays=groups[relay], pad_um2=pad["area_um2"],
                mos=sum(g["transistor_count"] for g in groups.values()),
                width_um=round(sum(g["gate_width_um"] for g in groups.values()), 6),
                folded_um2=round(sum(g["area_um2"] for g in groups.values())+pad["area_um2"], 6))


def digest(body):
    return sha256(body.encode()).hexdigest()


def simulate(trial, body, stop, shifts):
    path = BUILD / trial.key
    raw = path.with_suffix(".raw")
    log = path.with_suffix(".log")
    path.with_suffix(".sp").write_text(body)
    raw.unlink(missing_ok=True)
    subprocess.run(["ngspice", "-n", "-b", path.name+".sp", "-o", log.name], cwd=BUILD,
                   stdout=subprocess.DEVNULL, check=True, env={**os.environ, "OMP_NUM_THREADS":"1",
                                                              "OPENBLAS_NUM_THREADS":"1"})
    text = log.read_text()
    if any(s in text.lower() for s in ("warning", "error", "aborted")):
        raise RuntimeError(f"check ngspice diagnostics in {log}")
    lines = re.findall(r"(@\S+\[delvto\])\s*=\s*(\S+)", text)
    if len(lines) != len(shifts) or {k:float(v) for k,v in lines} != shifts:
        raise RuntimeError(f"wrong threshold shifts in {log}")
    t, v = trace.read_raw(raw, stop)
    sample_hash = trace.payload_sha256(raw)
    raw.unlink()
    return t, v, sample_hash


def pulse_metrics(data, trial, t, signals):
    """Measure data arrival relative to the same launch's tap and input overlap."""
    args = data["deck_args"]
    vdd = add2.PVT[args["corner"]][0]
    marks = data["edges"]
    words = args["words"]
    ports = int(args.get("boundary", False))
    fired = {}
    quiet, gaps = [], []
    for name in add2.expected(words[0], LINKS):
        rails = add2.rails(name)
        fired[name] = trace.events(rails, marks)
        peak, gap = check_pair(rails, fired[name], signals, t, vdd)
        quiet.append(peak)
        gaps.append(gap)
    levels = []
    for i, gates in enumerate(STAGES, ports):
        rises = marks[f"f{i}"]["rise_ps"]
        falls = marks[f"f{i}"]["fall_ps"]
        phases, widths, overlaps = [], [], []
        for out, op, *pins in gates:
            for j, (at, width, _) in enumerate(fired[out]):
                phases.append(at-rises[j])
                widths.append(width)
                if op == "sbuf" and trial.relay == "psbuf":
                    a, w, _ = fired[pins[0]][j]
                    overlaps.append(min(a+w, falls[j])-max(a, rises[j]))
                    if overlaps[-1] <= 0 or at <= rises[j] or at >= rises[j]+args["period"]:
                        raise ValueError(f"{out}: wrong evaluation tap at launch {j}")
        levels.append(dict(phase_ps=span(phases), width_ps=span(widths),
                           data_tap_overlap_ps=span(overlaps) if overlaps else None))
    result = dict(levels=levels, min_rail_gap_ps=round(min(gaps), 3),
                  peak_quiet_v=round(max(quiet), 5))
    if ports:
        times = [500+(j+2)*args["period"] for j in range(len(words))]
        expected = [(w & 3)+(w >> 2) for w in words]
        q = check_q(t, signals, marks, data["pins"], expected, times, vdd)
        result["q_margin_ps"] = round(min(min(a-lo, hi-a) for a, row in zip(times, q)
                                         for lo, hi in [row["stable_ps"]]), 3)
    if trial.mode == "phase":
        result["residual_ps"] = [span([abs(fired[name][2][0]-fired[name][1][0]-args["period"])
                                        for name, *_ in gates]) for gates in STAGES]
    result["output_rises_ps"] = [word["rise_ps"] for word in add2.vectors(data)["outputs"]]
    return result


def run(trial):
    body, stop, shifts = deck(trial)
    t, signals, sample_hash = simulate(trial, body, stop, shifts)
    args = trial.args()
    current = signals.pop("i(vdd)")
    energy = -add2.PVT[trial.corner][0]*sum((b-a)*(x+y)/2
                 for a, b, x, y in zip(t, t[1:], current, current[1:]))
    data = add2.trace(args, t, signals)
    result = dict(launches=len(args["words"]), period_ps=args["period"], step_ps=args["step"],
                  deck_sha256=digest(body), samples_sha256=sample_hash, overrides=len(shifts),
                  supply_pj_per_launch=round(energy/len(args["words"]), 6))
    try:
        result.update(add2.measure(data, t, signals))
        result.update(pulse_metrics(data, trial, t, signals))
        if result["window_ps"][0] >= result["window_ps"][1]:
            raise ValueError("no common result window")
        result["passed"] = True
    except ValueError as e:
        result.update(passed=False, reason=str(e))
    if trial.mode == "late":
        # The upper operand is the first point at which the tap gates the data.
        marks = data["edges"]
        result["first_relay"] = {k:marks[k] for k in ("a1t", "f0", "axt", "axf")}
        result["late_overlap_ps"] = round(marks["f0"]["fall_ps"][1] -
                                          marks["a1t"]["rise_ps"][1], 4)
    if trial.mode == "driver":
        result["launch_tap"] = trace.edges(t, signals["f0"], add2.PVT[trial.corner][0]/2)
    add2.write_json(BUILD / f"{trial.key}.json", result)
    print(trial.key, result.get("reason", "pass"), flush=True)
    return result


def trials():
    for corner in add2.PVT:
        yield Trial(corner, "psbuf")
    for active in (True, False):
        yield Trial("tt", "psbuf", "phase", critical=active)
    for relay in ("psbuf", "sbuf"):
        yield Trial("tt", relay, "rate", period=300)
    for corner in ("tt", "ss"):
        for relay in ("psbuf", "sbuf"):
            for mv in (0, 25, -25):
                yield Trial(corner, relay, "stress", data_mv=mv)
    for relay in ("psbuf", "sbuf"):
        yield Trial("tt", relay, "late")
    yield Trial("tt", "psbuf", "extracted")
    for mv in (25, 0, -25):
        yield Trial("ss", "psbuf", "driver", data_mv=mv)


def evidence(rows):
    report = add2.evidence(rows)
    report["source_sha256"] = {p:sha256((SURF / p).read_bytes()).hexdigest() for p in SOURCES}
    report["ports"] = {relay:inventory(relay) for relay in ("psbuf", "sbuf")}
    return report


def verify(rows):
    for key, row in rows.items():
        rejection = REJECTED.get(key)
        if rejection:
            if row["passed"] or not row["reason"].startswith(rejection):
                raise ValueError(f"{key} did not reproduce {rejection}")
        elif not row["passed"]:
            raise ValueError(f"{key} failed: {row['reason']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true", help="only the 16-word TT run")
    options = parser.parse_args()
    add2.sweep.fetch_models()
    rows = {}
    for trial in trials():
        shared.stage(BUILD / trial.corner, trial.corner)
        rows[trial.key] = run(trial)
        if options.quick:
            break
    add2.write_json(BUILD / ("quick.json" if options.quick else "results.json"), evidence(rows))
    verify(rows)


if __name__ == "__main__":
    main()
