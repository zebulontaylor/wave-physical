"""Fit the PC strobe chain at TT and measure repeated slots at three corners."""

import json
from argparse import ArgumentParser
from pathlib import Path

from surfing.burst_clock.check import hardware
from surfing.pc_clock import ORDER, WINDOWS, seed, source, update
from surfing.pc_clock.bench import START, endpoints, export, fixture, rf
from surfing.reference import hd
from surfing.reference.measure import energy
from surfing.sync.check import slews, transitions
from surfing.tile import trace
from surfing.tile.measure import span

# CPU interval and maximum integration step in ps.
CORNERS = {"tt": (40000, 15), "ff": (26000, 10), "ss": (192000, 65)}
GUARD = 20


def hashes(path):
    return {
        "deck_sha256": hd.digest(path / "run.sp"),
        "samples_sha256": trace.payload_sha256(path / "trace.raw"),
    }


def measure(path, deck, stop, replay):
    if not replay:
        return rf.run(path, deck, stop)
    if (path / "run.sp").read_text() != deck:
        raise ValueError(f"deck changed for {path}")
    return trace.read_raw(path / "trace.raw", stop)


def fit(dest, caps, replay):
    trim = seed()
    history = []
    for i in range(6):
        path = dest / "tt" / f"step{i}"
        t, s = measure(path, *fixture("tt", trim, caps), replay)
        edges = endpoints(t, s, 1.8)
        worst = max(abs(goal - v) for (goal, _, _), v in zip(ORDER, edges, strict=True))
        history.append(
            {"trim_ff": trim, "edge_ps": edges, "max_error_ps": round(worst, 3), **hashes(path)}
        )
        if worst < 6:
            export(dest, t, s, 1.8)
            record = {
                "target_ps": WINDOWS,
                "steps": history,
                "write_sha256": hd.digest(dest / "write.tsv"),
            }
            (dest / "fit.json").write_text(json.dumps(record, indent=2) + "\n")
            return trim
        trim = update(trim, edges)
    raise ValueError("TT clock did not converge")


def pulses(t, signal, v, period, n):
    """Require exactly one full pulse at each threshold per CPU interval."""
    details = {}
    for threshold in (0.1, 0.5, 0.9):
        e = trace.edges(t, signal, v * threshold)
        events = transitions(e)
        if [bit for _, bit in events] != [1, 0] * n or any(
            (x - START) // period != i // 2 for i, (x, _) in enumerate(events)
        ):
            raise ValueError(f"wrong pulse sequence at {threshold}: {events}")
        details[threshold] = e
    rise, fall = details[0.5]["rise_ps"], details[0.5]["fall_ps"]
    slew = slews(t, signal, v)
    return {
        "rise_ps": [round(x - START - i * period, 3) for i, x in enumerate(rise)],
        "fall_ps": [round(x - START - i * period, 3) for i, x in enumerate(fall)],
        "width_ps": trace.widths(details[0.5]),
        "rise_slew_ps": span(slew[:n]),
        "fall_slew_ps": span(slew[n:]),
    }, details


def characterize(t, s, v, period, slots):
    rows = {}
    signals = {}
    roots = [START + i * period for i in range(slots)]
    cpu = trace.edges(t, s["clk"], v * 0.5)
    if cpu["rise_ps"] != roots or set(trace.widths(cpu)) != {period / 2}:
        raise ValueError("wrong input waveform")
    for key in (*WINDOWS, "local", "cg", "g"):
        rows[key], signals[key] = pulses(t, s[key], v, period, slots)
    timing = energy(t, [-i for i in s["timing_amps"]], v, roots)
    total = energy(t, s["i(vdd)"], v, roots)
    # The first slot starts empty. The second also switches the falling
    # edge of the prior slot through the tail of the delay line.
    generator = timing["root_intervals_pj"][-1]
    rf_energy = total["root_intervals_pj"][-1] - generator
    pairs = list(zip(list(WINDOWS)[:6], list(WINDOWS)[1:7]))
    metrics = []
    for i, root in enumerate(roots):

        def rise(k, level=0.5, index=i):
            return signals[k][level]["rise_ps"][index]

        def fall(k, level=0.5, index=i):
            return signals[k][level]["fall_ps"][index]

        measure_gap = {a + "_to_" + b: round(rise(b, 0.1) - fall(a, 0.1), 3) for a, b in pairs}
        overlap = min(fall("return_word", 0.9), fall("write_window", 0.9)) - max(
            rise("return_word", 0.9), rise("write_window", 0.9)
        )
        branch = min(fall("cg", 0.9), fall("g", 0.9)) - max(rise("cg", 0.9), rise("g", 0.9))
        guard = root + period - max(fall(k, 0.1) for k in signals) - GUARD
        scale = period / 40000
        residual = max(
            abs((rise(k) if j == 0 else fall(k)) - root - goal * scale) for goal, k, j in ORDER
        )
        metrics.append(
            {
                "gap_ps": measure_gap,
                "return_write_overlap_ps": round(overlap, 3),
                "commit_row_overlap_ps": round(branch, 3),
                "commit_row_rise_skew_ps": round(rise("g") - rise("cg"), 3),
                "commit_row_fall_skew_ps": round(fall("g") - fall("cg"), 3),
                "next_pc_guard_ps": round(guard, 3),
                "max_scaled_error_ps": round(residual, 3),
                "sequence_passed": min(*measure_gap.values(), overlap, branch, guard + GUARD) >= GUARD,
            }
        )
    return {
        "pins": rows,
        "slots": metrics,
        "generator_slot_pj": generator,
        "rf_gate_slot_pj": round(rf_energy, 6),
        "generator_window_pj": timing["supply_energy_pj"],
        "sequence_passed": all(m["sequence_passed"] for m in metrics),
    }


def screen(path, corner, trim, caps, replay, period, slots, step):
    t, s = measure(path, *fixture(corner, trim, caps, period, slots, step), replay)
    _, v, temp = rf.CORNERS[corner]
    metrics = characterize(t, s, v, period, slots)
    tail = trace.edges(t, s[f"pt{len(trim) - 1}_{len(trim[-1]) - 1}"], 0.1 * v)
    stamp = START + period
    if slots == 2:
        metrics["tail_release_from_next_ps"] = round(tail["fall_ps"][0] - stamp, 3)
        metrics["tail_low_ps"] = round(tail["rise_ps"][1] - tail["fall_ps"][0], 3)
    meta = {
        "period_ps": period,
        "step_ps": step,
        "temperature_c": temp,
        "supply_v": v,
        "hardware": hardware(source(trim)),
        "caps": caps,
        **hashes(path),
    }
    if slots == 2:
        # Preserve the complete first waveform for receiver tests. The last
        # saved stamp can precede the next active CPU edge by one timestep.
        stop = next(i for i, stamp in enumerate(t) if stamp >= START + period)
        export(path.parent, t[:stop], {k: vals[:stop] for k, vals in s.items()}, v)
        meta["write_sha256"] = hd.digest(path.parent / "write.tsv")
    return meta | metrics


def study(dest, replay=False):
    if not replay:
        rf.stage(dest / "tt", "tt")
    trim = fit(dest, rf.library("tt")[0], replay)
    cases = {}
    for corner, (period, step) in CORNERS.items():
        p = dest / corner
        if corner != "tt" and not replay:
            rf.stage(p, corner)
        caps, _ = rf.library(corner)
        cases[corner] = screen(p / "pair", corner, trim, caps, replay, period, 2, step)
        cases[corner]["includes_sha256"] = {
            f: hd.digest(p / f) for f in ("models.spice", "hd.spice", "extra.spice")
        }
    return {"guard_ps": GUARD, "fit_sha256": hd.digest(dest / "fit.json"), "cases": cases}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--replay", action="store_true")
    args = parser.parse_args()
    record = study(args.dest, args.replay)
    (args.dest / "results.json").write_text(json.dumps(record, indent=2) + "\n")
    for name, data in record["cases"].items():
        print(name, data["sequence_passed"], data["generator_slot_pj"], data["pins"]["write_window"])
    raise SystemExit(int(not record["cases"]["tt"]["sequence_passed"]))
