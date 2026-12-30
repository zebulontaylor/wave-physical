"""Replay the paired tile crossings and bound shifts by the sampled intervals."""

import argparse
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.review import phase
from surfing.tile.trace import payload_sha256, read_raw


STAGES = {"tx": 0, "xor": 6, "result": 16}
MODES = ("on_loaded", "off_loaded")


def probes(report):
    pins = {"clk", "q0", "q30"}
    for dot in (0, 3):
        path = report["paths"][dot]
        for level in STAGES.values():
            for i in path[level]:
                pins.update((*phase.run.rail(i), f"f{i}"))
    return pins


def capture(folder, report, mode):
    raw = folder / mode / "trace.raw"
    digest = payload_sha256(raw)
    if digest != report["cases"][mode]["samples_sha256"]:
        raise ValueError(f"wrong samples in {raw}")
    time, signals = read_raw(raw, report["source"]["stop_ps"])
    return dict(samples_sha256=digest, time_fs=[round(t*1000) for t in time],
                voltage_uv={p: [round(v*1e6) for v in signals[p]] for p in sorted(probes(report))})


def crossings(time, volts, threshold, rising=True):
    """Bracket each transition and interpolate a separate point estimate."""
    if len(time) != len(volts):
        raise ValueError("missing sample")
    result = []
    for k in range(1, len(time)):
        a, b = volts[k-1], volts[k]
        crossed = a < threshold <= b if rising else b < threshold <= a
        if crossed:
            lo, hi = time[k-1], time[k]
            result.append((lo, hi, round(lo + (hi-lo)*(threshold-a)/(b-a))))
    return result


def verify(found, saved):
    # Archiving in whole fs and µV can move the rounded interpolation by 1 fs.
    if any(abs(midpoint - t) > 1 for (_, _, midpoint), t in zip(found, saved, strict=True)):
        raise ValueError("sample crossings disagree with the measured events")


def bracket(delayed, reference):
    """Bound a difference even when both transitions occur in the same sample gap."""
    return [(a[0]-b[1], a[1]-b[0]) for a, b in zip(delayed, reference, strict=True)]


def replay(data, report, mode):
    case = report["cases"][mode]
    source = report["source"]
    time, signals = data["time_fs"], data["voltage_uv"]
    if (data["samples_sha256"] != case["samples_sha256"] or set(signals) != probes(report)
            or len(time) != case["samples"] or time[0] != 0 or time[-1] != 1000*source["stop_ps"]
            or any(a >= b for a, b in zip(time, time[1:]))):
        raise ValueError("sample identity or time span differs from the paired tile")
    threshold = round(phase.run.CORNERS[report["corner"]][0]*500000)
    verify(crossings(time, signals["clk"], threshold),
           [1000*(source["rise_ps"] + i*source["period_ps"]) for i in range(len(source["words"]))])

    def pulse(i):
        rows = case["rows"][str(i)]
        fast = crossings(time, signals[f"f{i}"], threshold)
        verify(fast, [row[1] for row in rows])
        fired = []
        for bit, pin in zip((1, 0), phase.run.rail(i), strict=True):
            selected = [r for r in rows if r[4] == bit]
            starts = crossings(time, signals[pin], threshold)
            verify(starts, [r[0] for r in selected])
            verify(crossings(time, signals[pin], threshold, False), [r[0]+r[3] for r in selected])
            fired.extend(starts)
        return sorted(fired)

    def receiver(pin, edge):
        found = crossings(time, signals[pin], threshold, edge == "rise_ps")
        verify(found, [round(t*1000) for t in case["q_edges"][pin][edge]])
        return found

    delayed, reference = report["paths"][0], report["paths"][3]
    windows = {}
    for stage, level in STAGES.items():
        windows[stage] = [interval for x, y in zip(delayed[level], reference[level], strict=True)
                          for interval in bracket(pulse(x), pulse(y))]
    windows["q"] = [interval for edge in ("rise_ps", "fall_ps")
                    for interval in bracket(receiver("q0", edge), receiver("q30", edge))]
    return {name: [min(x for x, _ in rows), max(y for _, y in rows)] for name, rows in windows.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collect", action="store_true", help="extract both loaded tile runs")
    args = parser.parse_args()
    report = json.loads((HERE / "phase_tile_grouped.json").read_text())
    phase.check(report)
    folder = phase.BUILD / "grouped" / "tile" / "tt"
    samples = {} if args.collect else json.loads((HERE / "tile_samples.json").read_text())
    for mode in MODES:
        if args.collect:
            samples[mode] = capture(folder, report, mode)
        print(mode, "shift bounds (fs)", replay(samples[mode], report, mode))
    if args.collect:
        # One array per signal keeps every sampled point without a line per scalar.
        text = json.dumps(samples, indent=2)
        text = re.sub(r"\[[\s\d,\-]+\]", lambda m: json.dumps(json.loads(m[0])), text)
        (folder / "tile_samples.json").write_text(text + "\n")


if __name__ == "__main__":
    main()
