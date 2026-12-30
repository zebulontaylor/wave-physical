"""Check the ten internal storage traces against the stream and routed SDF.

Supply build/gate/<name> and build/vcs/run.<ID> from the wave-gate run.
The checker writes midpoints.json next to the output pin_checks.json.
If VCS stops early, the completed cases are still checked and the command
returns a failure for the incomplete run.
"""

import argparse
from collections import Counter, defaultdict
from pathlib import Path
import re

from prepare import check, check_screen, clock, digest, dump, launch


def delays(sdf):
    """Keep distinct rising and falling insertion delays in femtoseconds."""
    arcs = {}
    for src, dst, rise, fall in re.findall(r"\(INTERCONNECT (\S+) (\S+)" + launch.TRIPLET * 2, sdf):
        arcs[dst] = src, int(rise.replace(".", "")), int(fall.replace(".", ""))
    for inst, rise, fall in re.findall(r'\(CELLTYPE "sky130_fd_sc_hd__clkbuf_\d+"\)\s+'
                                      r"\(INSTANCE (\w+)\)\s+\(DELAY\s+\(ABSOLUTE\s+"
                                      r"\(IOPATH A X" + launch.TRIPLET * 2, sdf):
        arcs[inst + "/X"] = inst + "/A", int(rise.replace(".", "")), int(fall.replace(".", ""))
    return arcs


def insertion(arcs, pin):
    seen, rise, fall = set(), 0, 0
    while pin != "clk":
        if pin in seen or pin not in arcs:
            raise ValueError(f"missing or cyclic clock path at {pin}")
        seen.add(pin)
        pin, r, f = arcs[pin]
        rise += r
        fall += f
    return rise, fall


def propagation(section, inst, pins, cpin):
    # A latch can change when it opens or when D changes while it is open.
    # Match the measured event to its cause and exact annotated path delay.
    paths = {cpin: {t for t, v in pins[inst + "/" + cpin] if v == ("0" if cpin == "CLK_N" else "1")}}
    if cpin == "GATE":
        paths["D"] = {t for t, _ in pins[inst + "/D"]}
    offsets = {}
    for src in paths:
        rise_fall, = re.findall(rf"\(IOPATH (?:\((?:pos|neg)edge )?{src}\)? Q" + launch.TRIPLET * 2, section)
        offsets[src] = {val: int(dt.replace(".", "")) for val, dt in zip("10", rise_fall)}
    counts = Counter()
    for t, val in pins[inst + "/Q"]:
        if t < check.FIRST_SOURCE_FS:
            continue
        sources = [src for src in paths if val in "01" and t - offsets[src][val] in paths[src]]
        if not sources:
            raise ValueError(f"{inst}/Q changed at {t} fs without a matching annotated path")
        counts["+".join(sources)] += 1
    if not all(counts[src] for src in paths):
        raise ValueError(f"unexercised path at {inst}/Q: {counts}")
    return dict(counts)


def verify(folder, logs, info, data, tag, period):
    case = f"{tag}_{period}"
    sdf = (folder / f"{tag}.sdf").read_text()
    arcs = delays(sdf)
    rows = {r["name"]: r for c in data["corners"] if c["name"].startswith(tag + "_") for r in c["endpoints"]}
    step = period * 1000
    words = info["words"]
    _, expected = check.stimulus(logs / f"{case}_stimulus.log", info["top"], words, step)
    pins = defaultdict(list)
    with (logs / f"{case}_probe.log").open() as stream:
        for line in stream:
            code, t, name, val = line.split()
            if code != "P" or name not in info["probes"] or val not in ("0", "1", "x", "z"):
                raise ValueError(f"malformed probe: {line}")
            pins[name].append((int(t), val))
    results = {}
    for bit, inst in enumerate(info["middles"]):
        cpin = clock(info["storage"], bit)
        clk = inst + "/" + cpin
        rise, fall = insertion(arcs, clk)
        events = [(t, v) for t, v in pins[clk] if t >= check.FIRST_SOURCE_FS]
        if len(events) < 2 * (words + 1):
            raise ValueError(f"{clk}: incomplete clock trace")
        for i, event in enumerate(events):
            target = check.FIRST_SOURCE_FS + i * (step // 2) + (rise if i % 2 == 0 else fall)
            if event != (target, "10"[i % 2]):
                raise ValueError(f"{clk}: incorrect clock edge {i} at {event}, expected {target} fs")
        if cpin == "CLK_N" and pins[inst + "/RESET_B"] != [(0, "1")]:
            raise ValueError(f"{inst}: unexpected reset activity")
        sample = [events[2 * (i + 1) + int(bit >= 4)][0] for i in range(words)]
        pin = inst + "/D"
        # The digital latch samples at closure. A negative library hold
        # cannot make a next-word change before that edge safe here.
        margins = {v: [1000 * (max(0, rows[f"{pin}:{sense}"][k]) + data["uncertainty_ps"])
                       for k in ("setup_ps", "hold_ps")] for v, sense in (("0", "fall"), ("1", "rise"))}
        lines = [(t, f"D {t} {v}") for t, v in pins[pin]]
        lines += [(t, f"C {t} {i} {(expected[i] >> bit) & 1}") for i, t in enumerate(sample)]
        end = events[-1][0]
        trace = [s for t, s in sorted(lines) if t <= end] + [f"E {end}"]
        result = check.inspect(trace, margins, None, words, expected_edges_fs=sample)
        section, = [s for s in sdf.split("\n (CELL\n") if f"(INSTANCE {inst})" in s]
        counts = propagation(section, inst, pins, cpin)
        src, r, f = arcs[info["captures"][bit] + "/D"]
        lines = (logs / f"{case}_bit{bit}_events.log").read_text().splitlines()
        stop = int(lines[-1].split()[1])
        observed = [line for line in lines if line.startswith("D ")]
        predicted = [f"D {t + delay} {v}" for t, v in pins[src]
                     if (delay := r if v == "1" else f) + t < stop]
        if src != inst + "/Q" or predicted != observed:
            raise ValueError(f"{inst}: capture D trace differs from Q plus wire delay")
        result.update(rise_insertion_fs=rise, fall_insertion_fs=fall, q_events_by_path=counts)
        results[pin] = result
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("logs", type=Path)
    args = parser.parse_args()
    info = check.read(args.folder / "manifest.json")
    data = check.read(args.folder / "timing.json")
    cases = check.gate_cases(args.folder / "cases.json")
    check_screen(info, cases)
    if any(digest(args.folder / p) != h for p, h in info["sha256"].items()):
        raise ValueError("gate export changed")
    reports = check.check(args.folder, args.logs)
    results = {}
    for tag, period, latency in cases:
        if latency != 2:
            raise ValueError("expected two-cycle capture")
        case = f"{tag}_{period}"
        if not reports[case]["passed"]:
            print(f"FAIL {case}: see pin_checks.json for output or trace failure")
            continue
        results[case] = verify(args.folder, args.logs, info, data, tag, period)
        print(f"PASS {case}: 10 internal D pins × {info['words']} words, local clocks and Q paths")
    dump(args.logs / "midpoints.json", results)
    return int(len(results) != len(cases))


if __name__ == "__main__":
    raise SystemExit(main())
