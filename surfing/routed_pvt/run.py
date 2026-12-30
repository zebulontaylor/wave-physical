"""Measure coupled TX2 circuits at fixed read phases and row threshold offsets."""

from argparse import ArgumentParser
from bisect import bisect_left
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.compact_rc import dot
from surfing.compact_wire.measure import phases, window
from surfing.lean_ocv import offsets

BASE = "tile680_coupled"
GUIDE = "guide640_coupled"
MODELS = {"tt": BASE, "ff": "tight460_ff", "ss": "tight2160_ss"}
SHARED = {"ff": 1240, "ss": 6170}
POWER_UP_PS = 1500
# Process, period (ps), read (ps), threshold change in row 0 (mV).
CASES = {
    "ff": ("ff", 450, 1250, 0),
    "ff_auto": ("ff", 450, 1250, 0),
    "ss": ("ss", 2160, 6120, 0),
    "split": ("tt", 680, 1950, 25),
    "guide_ff": ("ff", 430, 1230, 0),
    "guide_ss": ("ss", 2160, 6140, 0),
    "guide_split": ("tt", 640, 1920, 25),
    "guide_reverse": ("tt", 640, 1920, -25),
    "guide_fast_clock": ("tt", 640, 1920, 25),
    "folded_dot_ff": ("ff", 460, 1250, 0),
    "folded_dot_ss": ("ss", 2160, 6070, 0),
    "folded_dot_duty": ("ss", 2160, 6070, 0),
}


def archive(name):
    return json.loads((dot.HERE / "evidence" / f"{name}.json").read_bytes())


def nominal(case):
    if case.startswith("folded_dot_"):
        return json.loads((HERE.parent / "folded_rc/evidence/routed_tt640.json").read_bytes())
    return archive(GUIDE if case.startswith("guide_") else BASE)


def hardware(text):
    """Hash the ordered transistor instances, resistors and capacitors."""
    cards = [s for s in text.splitlines()[1:] if s.startswith(("X", "R", "C"))]
    return dict(cards=len(cards), sha256=sha256("\n".join(cards).encode()).hexdigest())


def fast_spine(d):
    """Lower |Vt| in both transistors of the 14 inverter pairs on each spine."""
    masters = {}
    for cell in d["cell_files"]["narrow.spice"].split(".subckt ")[1:]:
        kind = cell.split()[0]
        if not kind.startswith("inv_"):
            continue
        masters[kind] = {}
        for line in cell.splitlines():
            if line.startswith("M"):
                name, _, gate, _, _, model, *_ = line.split()
                if gate != "in":
                    raise ValueError(f"Unexpected inverter gate in {kind}")
                masters[kind][name.lower()] = {"sky130_fd_pr__nfet_01v8__model": -.025,
                                               "sky130_fd_pr__pfet_01v8__model": .025}[model]
    rows = {s.split()[0]:s.split()[-1] for s in d["deck"].splitlines()
            if re.match(r"Xb\d+_(neg|clk)\d+ ", s)}
    required = {f"Xb{k}_{node}" for k in range(4) for j in range(14)
                for node in (f"neg{j}", f"clk{j+1}")}
    if rows.keys() != required:
        raise ValueError("Changed timing spine")
    shifts = {f"@m.{name.lower()}.{fet}[delvto]": delta for name,kind in rows.items()
              for fet,delta in masters[kind].items()}
    if Counter(shifts.values()) != {-.025:112, .025:112}:
        raise ValueError("Expected 112 NMOS and 112 PMOS devices")
    return shifts


def perturb(d, mv, differential=False):
    """Read operand-gated NMOS names from the actual generated arithmetic masters."""
    devices = {}
    arithmetic = d["annotation"]["profile"] + ".spice"
    for cell in d["cell_files"][arithmetic].split(".subckt ")[1:]:
        kind = cell.split()[0]
        if kind not in offsets.EVALUATORS:
            continue
        names = []
        for line in cell.split(".ends")[0].splitlines():
            if line.startswith("M"):
                name, _, gate, _, _, model, *_ = line.split()
                if re.fullmatch("[abc][tf]", gate) and model == "sky130_fd_pr__nfet_01v8__model":
                    names.append(name.lower())
        devices[kind] = names
    if {k:len(set(names)) for k,names in devices.items()} != offsets.EVALUATORS:
        raise ValueError("Unexpected arithmetic stacks")
    graph = d["graph"]
    rows = offsets.by_row(graph)
    shifts = {f"@m.xg{n['id']}.{device}[delvto]": (mv if rows[n["id"]] == 0 else -mv)/1000
              for n in graph["nodes"] if n["op"] != "sbuf" for device in devices[n["op"]]}
    if Counter(shifts.values()) != {.025:3032, -.025:3032}:
        raise ValueError("Expected 3,032 shifted evaluation devices per logical row")
    if differential:
        shifts = dict.fromkeys(shifts, .025) | fast_spine(d)
    # Batch simulation starts .tran after .endc. Confirm each BSIM4 value first.
    text = d["deck"]
    if text.count("\n.endc\n.tran ") != 1 or "delvto" in text:
        raise ValueError("Expected a single unmodified batch transient")
    commands = "".join(f"alter {pin} = {v}\nprint {pin}\n" for pin, v in shifts.items())
    return dict(d, deck=text.replace(".endc\n", commands + ".endc\n")), shifts


def power_up(d):
    """Start FF at zero rail voltage. Keep clear asserted through stabilization."""
    # Shift the entire stimulus, including clear release, by 1.5 ns.
    delay = POWER_UP_PS
    supply = d["supply_v"]
    src = d["source"]
    text = d["deck"]
    start, end = text.index("Vdd vdd 0 "), text.index("Xb0_neg0 ")
    sources = text[start:end]

    def shift(match):
        return f"{float(match[1])+delay:g}p"

    moved = re.sub(r"(\d+(?:\.\d+)?)p\b", shift, sources)
    moved = moved.replace(f"Vdd vdd 0 {supply}\n",
                          f"Vdd vdd 0 PWL(0 0 900p {supply})\n")
    moved = moved.replace(f"Vclear clear 0 PWL(0 {supply} ",
                          f"Vclear clear 0 PWL(0 0 900p {supply} ")
    if (f"Vdd vdd 0 PWL(0 0 900p {supply})" not in moved or
            f"Vclear clear 0 PWL(0 0 900p {supply} " not in moved or
            sources.count("Vd") != (33 if d["name"] == "dot4" else 65)):
        raise ValueError("Unexpected FF supply or held sources")
    stop = src["stop_ps"]
    step = d["step_ps"]
    tran = f".tran {step}p {stop}p 0 {step}p"
    shifted = f".tran {step}p {stop+delay}p 0 {step}p"
    if text.count(tran) != 1:
        raise ValueError("Unexpected transient")
    deck = text.replace(sources, moved).replace(tran, shifted)
    source = dict(src, rise_ps=src["rise_ps"]+delay, stop_ps=stop+delay)
    return dict(d, deck=deck, source=source)


def duty(d, permille):
    """Change only the primary clock's falling edges, preserving all data ramps."""
    from surfing.sweep import source
    src = d["source"]
    period = src["period_ps"]
    high = round(period*permille/1000)
    roots = [src["rise_ps"]+j*period for j in range(len(src["words"]))]

    def clock(width):
        return source("clk", "clk 0", roots, float(width), [d["supply_v"]]*len(roots))

    initial = clock(period/2)
    if not 30 < high < period-30 or d["deck"].count(initial) != 1:
        raise ValueError("Invalid duty or missing root clock")
    return dict(d, deck=d["deck"].replace(initial, clock(high)), source=dict(src, high_ps=high))


def design(case):
    corner, period, _, mv = CASES[case]
    ref = nominal(case)
    route = dot.ROUTE.parent / ref["annotation"]["route"]
    if case.startswith("folded_"):
        from surfing.folded_rc.run import prepare
        d = prepare(route, period, corner, CASES[case][2])
    else:
        d = dot.dot_design(route, period, 70, (), coupled=True, corner=corner)
    for key, value in ref["annotation"].items():
        if key != "ideal_deck_sha256" and d["annotation"][key] != value:
            raise ValueError(f"Route changed at {key}")
    if (d["source"]["words"] != ref["source"]["words"] or
            any(sha256(t.encode()).hexdigest() != ref["includes_sha256"][k]
                for k, t in d["cell_files"].items())):
        raise ValueError("Changed tile inputs or cell geometry")
    if corner == "tt" and sha256(d["deck"].encode()).hexdigest() != ref["deck_sha256"]:
        raise ValueError("Changed TT reference deck")
    if corner == "ff" and case != "ff_auto":
        d = power_up(d)
    if case == "folded_dot_duty":
        d = duty(d, 625)
    return perturb(d, mv, case == "guide_fast_clock") if mv else (d, {})


def complete_overlap(report):
    """Require the whole next input before both the old result and its RX pin."""
    if not isinstance(report["handoffs"], list) or "tx" not in report["half_supply"]:
        return False
    rows = report["handoffs"]
    inputs = report["half_supply"]["tx"]
    pairs = 2*report["coverage"]["transmitters"]
    if len(rows) != len(report["source"]["words"])-1 or len(inputs) != len(rows):
        return False
    for j, (edge, gates) in enumerate(zip(rows, inputs, strict=True), 1):
        tx = edge["tx"]
        if (edge["new_launch"] != j or gates["new_launch"] != j or
                tx["rise_ps"] != gates["input_span_ps"] or tx["pairs"] != pairs or
                tx["before_first_rx"] != pairs or
                min(gates["old_arithmetic_high"], gates["old_arithmetic_pending"]) <= 0):
            return False
        for key in ("gate", "rx"):
            arrival = edge["old_rx_ps" if key == "rx" else "old_output_ps"][0]
            if not tx[f"lead_{key}_ps"] == round(arrival-tx["rise_ps"][1], 3) > 0:
                return False
    return True


def startup(case, d, folder):
    """Preserve any DC warning and check the solved pin levels before launch."""
    log = (folder/"run.log").read_text()
    warning = "Warning: Dynamic gmin stepping failed"
    messages = [s for s in log.splitlines() if re.search(r"warning|error|abort", s, re.I)]
    if messages and (case != "ff_auto" or messages != [warning] or
                     "Note: True gmin stepping completed" not in log):
        raise ValueError("Check the ngspice log")
    if "no. of data rows" not in log.lower():
        raise ValueError("Missing ngspice completion")
    time, values = dot.read_raw(folder/"trace.raw", d["source"]["stop_ps"])
    values.pop("i(vdd)")
    clears = {p for p in values if p.endswith("_clear")}
    n = len(d["pins"]["q"])
    if clears != {f"pin_xrx{j}_clear" for j in range(n)} or len(values) != {10:2051, 40:8201}[n]:
        raise ValueError("Unexpected voltage probe set")
    released_at = d["source"]["rise_ps"]-100
    dc = max(j for j,t in enumerate(time) if t <= released_at+.001) if released_at > 100 else 0
    low = max(abs(w[dc]) for p,w in values.items() if p not in clears)
    high = min(values[p][dc] for p in clears)
    index = max(j for j,t in enumerate(time) if t <= d["source"]["rise_ps"]-15+.001)
    prelaunch = max(abs(w[index]) for pin,w in values.items() if pin not in clears)
    if time[index] < 150 or max(low, prelaunch) > .1*d["supply_v"] or high < .9*d["supply_v"]:
        raise ValueError("Initial or prelaunch voltages outside 10/90% limits")
    # The routed clear sinks can still be falling at the first clock edge.
    # Check release relative to the earliest actual receiver input instead.
    falls = [[t for t in dot.edges(time, values[p], .1*d["supply_v"])["fall_ps"]
              if t >= released_at] for p in clears]
    if any(len(times) != 1 for times in falls):
        raise ValueError("Each receiver must see one clear release")
    released = max(times[0] for times in falls)
    rx = [p for p in values if re.fullmatch("pin_xrx[0-9]+_(one|zero)", p)]
    first = min(t for p in rx for t in dot.edges(time, values[p], .5*d["supply_v"])["rise_ps"]
                if t >= released_at)
    if released >= first:
        raise ValueError("Receiver input before clear release")
    result = dict(messages=messages, initial_low_max_v=round(low,9),
                  initial_clear_min_v=round(high,9), prelaunch_ps=round(time[index],3),
                  prelaunch_max_v=round(prelaunch,9), clear_10_ps=released,
                  first_receiver_50_ps=first)
    if dc:
        # Account for all power-on activity separately, and verify the circuit
        # is quiet for the full 100 ps preceding clear release at the source.
        k = bisect_left(time, POWER_UP_PS)
        vdd = d["supply_v"]
        peaks = {p:max(w[:k]) for p,w in values.items() if p not in clears}
        quiet = max(max(map(abs, w[k-1:index+1])) for p,w in values.items() if p not in clears)
        clear = min(min(values[p][k-1:dc+1]) for p in clears)
        q_peak = max(peaks[p] for p in d["pins"]["q"])
        if quiet >= .1*vdd or clear < .9*vdd or q_peak >= .5*vdd:
            raise ValueError("Unsettled circuit or receiver transition during power-up")
        result.update(ramp_ps=900, reset_end_ps=released_at, quiet_start_ps=POWER_UP_PS,
                      quiet_max_v=round(quiet,6), clear_min_v=round(clear,6),
                      powerup_q_max_v=round(q_peak,6),
                      rx_above_half=sum(peaks[p] >= .5*vdd for p in rx),
                      pins_above_half=sum(v>=.5*vdd for v in peaks.values()),
                      drivers_above_half=sum(v>=.5*vdd for p,v in peaks.items()
                                             if re.fullmatch("[tn][0-9]+",p)),
                      assists_above_half=sum(v>=.5*vdd for p,v in peaks.items()
                                             if re.fullmatch("f[0-9]+",p)))
    return result


def shared_reads(row, d, folder, center):
    """Test one read on both wire layouts, preserving the original fixed verdict."""
    requested = {center-20, center, center+20}
    missing = requested - {x["delay_ps"] for x in row["read_trials"]}
    if missing:
        src = d["source"]
        roots = [src["rise_ps"] + j*src["period_ps"] for j in range(len(src["words"]))]
        time, signals = dot.read_raw(folder/"trace.raw", src["stop_ps"])
        time, signals = window(time, signals, row.get("audit_start_ps"))
        trials, _, _ = phases(dict(d, carry_read_ps=center), time, signals, roots)
        row["read_trials"].extend(x for x in trials if x["delay_ps"] in missing)
        row["read_trials"].sort(key=lambda x:x["delay_ps"])
    good = {x["delay_ps"] for x in row["read_trials"] if not x["bad_bits"] and "windows" in x}
    if (requested <= good and center not in row["guarded_read_ps"] and
            any(a <= center-20 and center+20 <= b for a,b in row["common_q_bands_ps"])):
        row["guarded_read_ps"] = sorted(row["guarded_read_ps"]+[center])
    return requested


def check(case, d, shifts, folder):
    corner, period, center, mv = CASES[case]
    status = startup(case, d, folder)
    log = (folder/"run.log").read_text()
    offsets.verify(shifts, log)
    # The existing forced-phase check adds three reads without changing the deck.
    row = dot.measure(dict(d, carry_read_ps=center), folder)
    if "ramp_ps" in status:
        status["from_power_on_errors"] = row["errors"]
        status["from_power_on_verdict"] = row["verdict"]
        row = dot.measure(dict(d, carry_read_ps=center), folder, start_ps=POWER_UP_PS)
    includes = nominal(case)["includes_sha256"]
    includes["models.spice"] = archive(MODELS[corner])["includes_sha256"]["models.spice"]
    if row["includes_sha256"] != includes:
        raise ValueError("Changed process model or cell library")
    row["fixed_read_ps"] = row.pop("carry_read_ps")
    row["startup"] = status
    if status["messages"]:
        row["errors"]["solver_warning"] = 1
    row["hardware"] = hardware(d["deck"])
    row["row_shift_mv"] = [mv, -mv]
    if case == "guide_fast_clock":
        row["row_shift_mv"] = [25, 25]
        row["spine_shift_mv"] = {"nmos": -25, "pmos": 25}
    row["verified_offsets"] = len(shifts)
    row["complete_overlap"] = complete_overlap(row)
    if not row["complete_overlap"]:
        row["errors"]["overlap"] = 1
    for name, family in row["quality"].items():
        if (family["incomplete_groups"] or family["observed_rises"] != family["expected_rises"]
                or family["min_peak"]["volts"] < .9*d["supply_v"]
                or family["max_reset"]["volts"] >= .1*d["supply_v"]):
            row["errors"][f"{name}_quality"] = 1
    if row["errors"]:
        row["verdict"] = "fail"
    # Keep the preselected phase and its failure, even if the center inferred
    # from this waveform works. The second check has no predictive claim.
    row["centered_read_ps"] = None
    if row["common_q_bands_ps"]:
        a, b = max(row["common_q_bands_ps"], key=lambda ab: ab[1]-ab[0])
        midpoint = 10*round((a+b)/20)
        if midpoint in row["guarded_read_ps"]:
            row["centered_read_ps"] = midpoint
    row["pass_after_centering"] = (row["centered_read_ps"] is not None and
                                    not set(row["errors"]) - {"fixed_read"})
    retain = {2*period, 3*period, center-20, center, center+20}
    if corner in SHARED:
        retain.update(shared_reads(row, d, folder, SHARED[corner]))
    if case in ("guide_split", "guide_reverse", "guide_fast_clock"):
        for delay in (1930, 1940):
            retain.update(shared_reads(row, d, folder, delay))
    if row["centered_read_ps"] is not None:
        retain.update(row["centered_read_ps"]+delta for delta in (-20,0,20))
    (folder/"results.json").write_text(json.dumps(row, indent=2, allow_nan=False)+"\n")
    row["read_trials"] = [x for x in row["read_trials"] if x["delay_ps"] in retain]
    row["first_failure"] = {k:v for k,v in row.pop("audit_at_2t")["first"].items() if k != "q"}
    for field in ("passing_q_delays_ps", "tx_peaks"):
        row.pop(field)
    return row


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("case", choices=CASES)
    p.add_argument("--scratch", type=Path, required=True)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--simulate", action="store_true")
    mode.add_argument("--save", action="store_true", help="archive only on matching remeasurement")
    args = p.parse_args()
    d, offsets_by_id = design(args.case)
    folder = args.scratch / args.case
    if args.simulate:
        dot.stage(d, folder)
        try:
            dot.simulate(folder)
        except RuntimeError:
            # Only this diagnostic can retain the documented DC fallback.
            # startup() still checks its exact messages and completion.
            if args.case != "ff_auto":
                raise
    row = check(args.case, d, offsets_by_id, folder)
    text = json.dumps(row, allow_nan=False, separators=(",", ":"))+"\n"
    path = folder/"summary.json"
    if args.save:
        if path.read_text() != text:
            raise ValueError("Measurements changed")
        (HERE/f"{args.case}.json").write_text(text)
    else:
        path.write_text(text)
    print(args.case, row["verdict"], row["errors"], row["common_q_bands_ps"], row["data_extrema"])
    return int(row["verdict"] != "pass")


if __name__ == "__main__":
    raise SystemExit(main())
