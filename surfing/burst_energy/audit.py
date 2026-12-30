"""Check the pulse inventory and reintegrate the clock fixture's VDD and gate currents."""

import gzip
import itertools
import json
import math
import re
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path
from struct import iter_unpack, pack

from surfing.burst_clock import bench, check
from surfing.burst_energy.adapter import Gate, hardware
from surfing.reference import hd
from surfing.reference.measure import energy
from surfing.tile import trace
from surfing.tile.measure import span

HERE = Path(__file__).resolve().parent
THRESHOLDS = (10, 50, 90)
CAPTURE = ("cappa", "caproot0", "caproot1")
OUTPUTS = ("sp0", "pin_xsp1_a")
INVERSE = ("sp0n", "permit")
SCHEDULE = bench.Trial(slots="RAAIAI", step=3)
STOP = SCHEDULE.stop()
PINS = (
    "pin_xcappa_a",
    "pin_xcaproot0_a",
    "pin_xcaproot1_a",
    *(f"pin_xlc{i}_a" for i in range(4)),
    "pin_xsp0_a",
)


def events(t, voltage, invert=False):
    vdd = SCHEDULE.supply
    if invert:
        voltage = [vdd - v for v in voltage]
    if max(voltage[0], voltage[-1]) >= 0.1 * vdd:
        raise ValueError("expected quiet boundary")
    result = {}
    for threshold in THRESHOLDS:
        marks = trace.edges(t, voltage, vdd * threshold / 100)
        result[str(threshold)] = [marks["rise_ps"], marks["fall_ps"]]
    return result


def validate_edges(marks, pulses, slot, pin, stop=STOP):
    """Reject even short glitches, partial pulses and wrong-slot launches."""
    if set(marks) != set(map(str, THRESHOLDS)):
        raise ValueError(f"{pin} needs 10/50/90 percent edges")
    n = len(pulses)
    for rise, fall in marks.values():
        if len(rise) != n or len(fall) != n:
            raise ValueError(f"extra or missing pulse on {pin}")
    for i, ref in enumerate(pulses):
        times = [marks[k][0][i] for k in ("10", "50", "90")]
        times += [marks[k][1][i] for k in ("90", "50", "10")]
        left = marks["10"][1][i - 1] if i else 0
        if not all(a < b for a, b in zip([left, *times], [*times, stop])):
            raise ValueError(f"nonmonotone pulse on {pin}")
        if not ref < times[0] or (slot and times[-1] >= ref + bench.PERIOD):
            raise ValueError(f"wrong slot on {pin}")


def permit_margins(clock, disable):
    """The gate must change state in the low gap, clear of both adjacent ramps."""
    rises, falls = clock["10"]
    start, end = disable["10"]
    low, high = disable["90"]
    count = len(start)
    if len(rises) != 5 * count or len(falls) != 5 * count or count == 0:
        raise ValueError("expected one disable interval per five-clock command")
    # disable is the complement of permit. Count 10% for the loss of a
    # guaranteed high and 90% for arrival at a guaranteed low.
    margin = {
        "after_second": [start[k] - falls[5 * k + 1] for k in range(count)],
        "before_third": [rises[5 * k + 2] - low[k] for k in range(count)],
        "after_fifth": [high[k] - falls[5 * k + 4] for k in range(count)],
        "before_restart": [rises[5 * k] - end[k - 1] for k in range(1, count)],
    }
    return {k: round(min(v), 3) for k, v in margin.items() if v}


def inventory(gated):
    counts = {k: 5 for k in ("clk", "port_clk", *PINS, *CAPTURE, "lc0", "lc1", "lc2", "lc3")}
    counts.update(select=1, burst_g=1, slow_clk=1)
    counts.update((k, 2 if gated else 5) for k in OUTPUTS)
    if gated:
        counts.update(sp0n=2, permit=1)
    return counts


def clock_report(crossings, gated):
    counts = inventory(gated)
    if counts.keys() != crossings.keys():
        raise ValueError("incomplete pin set")
    roots = SCHEDULE.roots()
    accepted = [r for slot, r in zip(SCHEDULE.slots, roots, strict=True) if slot == "A"]
    for pin, count in counts.items():
        stamps = roots if pin == "slow_clk" else accepted
        # The slow clock ramps before its stated half-supply crossing.
        refs = [x - (SCHEDULE.ramp if pin == "slow_clk" else 0) for x in stamps for _ in range(count)]
        validate_edges(crossings[pin], refs, pin != "permit", pin)
    half = {key: m["50"] for key, m in crossings.items()}
    if half["slow_clk"] != [roots, [r + SCHEDULE.high for r in roots]]:
        raise ValueError("changed external clock")
    metrics = {}
    for pin in ("clk", "port_clk", "select", "sp0", *CAPTURE):
        up, down = half[pin]
        metrics[pin] = {
            "rise_ps": span([t - accepted[i // counts[pin]] for i, t in enumerate(up)]),
            "high_ps": span([b - a for a, b in zip(up, down, strict=True)]),
        }
    # Check that the short train came from the first two clocks, even if
    # unrelated extra edges elsewhere had exactly the right pulse count.
    delay = []
    for pin in OUTPUTS:
        for i, t in enumerate(half[pin][0]):
            src = 5 * (i // counts[pin]) + i % counts[pin]
            delta = t - half["pin_xsp0_a"][0][src]
            if not 0 < delta < 320:
                raise ValueError(f"unexpected launch index for {pin} edge {i}")
            delay.append(delta)
    skew = [max(group) - min(group) for group in zip(*(half[k][0] for k in PINS), strict=True)]
    row = {
        "pins": len(counts),
        "checked_pulses": sum(len(k[0]) for k in half.values()),
        "root_skew_ps": span(skew),
        "branch_delay_ps": span(delay),
        "measurements": metrics,
    }
    if gated:
        row["permit_margin_ps"] = permit_margins(crossings["pin_xsp0_a"], crossings["permit"])
        if min(row["permit_margin_ps"].values()) < 26:
            raise ValueError("gate enable within 26 ps of a clock pulse")
    return row


def currents(time, signals, gated):
    columns = [time, signals["i(vdd)"]] + ([signals["gate_amps"]] if gated else [])
    return b"".join(pack("<ddd" if gated else "<dd", *r) for r in zip(*columns, strict=True))


def charge(data, gated, stop=STOP, step=SCHEDULE.step, *, roots=None):
    cols = list(zip(*iter_unpack("<ddd" if gated else "<dd", data), strict=True))
    time, current = cols[:2]
    if (
        len(time) < 2
        or time[0] != 0
        or abs(time[-1] - stop) > 0.001
        or not all(math.isfinite(x) for col in cols for x in col)
        or any(not 0 < b - a <= step + 0.001 for a, b in itertools.pairwise(time))
    ):
        raise ValueError("current trace does not cover the transient")
    boundaries = list(range(bench.PERIOD, stop, bench.PERIOD)) if roots is None else roots
    row = energy(time, current, SCHEDULE.supply, boundaries)
    row["slot_pj"] = [row.pop("before_first_edge_pj"), *row.pop("root_intervals_pj")]
    row["peak_mw"] = round(-min(current) * 1000 * SCHEDULE.supply, 6)
    row["mean_mw"] = round(row["supply_energy_pj"] * 1000 / stop, 6)
    row["samples"] = len(time)
    if gated:
        row["gate_pj"] = energy(time, [-x for x in cols[2]], SCHEDULE.supply, boundaries)[
            "supply_energy_pj"
        ]
    return row


def collect(path, deck, output, gated):
    if (path / "run.sp").read_text() != deck:
        raise ValueError("simulation deck differs")
    log = (path / "run.log").read_text()
    if "Using SPARSE" not in log or re.search("error|warning|abort", log, re.IGNORECASE):
        raise ValueError(f"check {path / 'run.log'}")
    raw = path / "trace.raw"
    t, s = trace.read_raw(raw, SCHEDULE.stop())
    if re.findall(r"No\. of Data Rows\s*:\s*(\d+)", log) != [str(len(t))]:
        raise ValueError("incomplete waveform")
    with raw.open("rb") as f:
        version = re.search(rb"ngspice-[\d.]+", f.read(512))[0].decode()
    model = {file: hd.digest(path / file) for file in ("models.spice", "hd.spice", "latch.spice")}
    edges = {pin: events(t, s[pin], pin in INVERSE) for pin in inventory(gated)}
    data = currents(t, s, gated)
    output.mkdir(parents=True, exist_ok=True)
    (output / (path.name + ".iv.gz")).write_bytes(gzip.compress(data, mtime=0))
    payload = (json.dumps(edges, separators=(",", ":")) + "\n").encode()
    (output / (path.name + ".pins.json")).write_bytes(payload)
    return {
        "ngspice": version,
        "includes_sha256": model,
        "deck_sha256": hd.digest(path / "run.sp"),
        "samples_sha256": trace.payload_sha256(raw),
        "pins_sha256": sha256(payload).hexdigest(),
        "iv_sha256": sha256(data).hexdigest(),
        "enable": check.enable(SCHEDULE, t, s),
    }


def schedule(select_ff):
    return replace(SCHEDULE, trim=replace(SCHEDULE.trim, select=select_ff))


def compare(output, summaries, *, select_ff=SCHEDULE.trim.select):
    result = {}
    crossings = {}
    expected = json.loads((HERE.parent / "root_drive/dot.json").read_text())["includes_sha256"]
    for name in ("original", "gated"):
        gated = name == "gated"
        row = summaries[name]
        payload = (output / (name + ".pins.json")).read_bytes()
        data = gzip.decompress((output / (name + ".iv.gz")).read_bytes())
        model = {key: expected[key] for key in ("models.spice", "hd.spice", "latch.spice")}
        if (
            row["includes_sha256"] != model
            or row["ngspice"] != summaries["original"]["ngspice"]
            or row["pins_sha256"] != sha256(payload).hexdigest()
            or row["iv_sha256"] != sha256(data).hexdigest()
            or min(row["enable"]["slack_ps"].values()) < 0
        ):
            raise ValueError("changed simulation evidence or failed request timing")
        crossings[name] = json.loads(payload)
        result[name] = dict(row, **clock_report(crossings[name], gated), power=charge(data, gated))
    delta = {}
    for key in ("clk", "port_clk", "select", "sp0", *CAPTURE):
        row = {}
        for idx, edge in enumerate(("rise_ps", "fall_ps")):
            base = crossings["original"][key]["50"][idx]
            new = crossings["gated"][key]["50"][idx]
            if key == "sp0":
                base = [v for j, v in enumerate(base) if j % 5 < 2]
            row[edge] = span([b - a for a, b in zip(base, new, strict=True)])
        delta[key] = row
    extra = (
        result["gated"]["power"]["supply_energy_pj"] - result["original"]["power"]["supply_energy_pj"]
    )
    route = json.loads((HERE.parent / "registered_route/dot4_reg.json").read_bytes())["route"]
    return {
        "schedule": asdict(schedule(select_ff)),
        "gate": asdict(Gate()),
        "hardware": hardware(Gate()),
        "inherited_spef_sha256": route["sha256"]["routed.spef"],
        "cases": result,
        "edge_change_ps": delta,
        "fixture_change_pj": round(extra, 6),
    }


def verify(folder=HERE / "pilot"):
    row = json.loads((folder / "screen.json").read_bytes())
    replay = compare(folder, row["cases"], select_ff=row["schedule"]["trim"]["select"])
    if json.loads(json.dumps(replay, allow_nan=False)) != row:
        raise ValueError("clock or current replay differs")
    return row


if __name__ == "__main__":
    print(verify()["edge_change_ps"])
