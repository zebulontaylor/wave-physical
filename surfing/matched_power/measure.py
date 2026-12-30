"""Check local D/CLK/Q signals and read every registered word at the tile ports."""

import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
import json
from math import ceil
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.matched_power import pipe
from surfing.readout import liberty, registered, replay
from surfing.reference import hd
from surfing.reference.measure import band
from surfing.sync.check import check_changes, slews, transitions
from surfing.sync.limits import bound
from surfing.tile import run, trace
from surfing.tile.measure import span

VDD = 1.8
WIDTH = {"launch": 64, "midpoint": 84, "result": 40}
DEPTH = {"launch": 0, "midpoint": 1, "result": 2}
ARCHIVE = pipe.ROOT / "pareto/gate/results/pareto_pipe2d_floor.json"


def launch_tables(library):
    """Extract the wider input flop's constraints from the same pinned TT library."""
    spec = json.loads((liberty.HERE / "registered-limits.json").read_bytes())
    if hd.digest(library) != spec["sha256"]:
        raise ValueError("wrong SKY130 HD TT Liberty file")
    cell = library.read_text().split('cell ("sky130_fd_sc_hd__dfxtp_2") {')[1].split('pin ("Q")')[0]
    tables = {}
    for arc in cell.split("timing () {")[1:]:
        kind = re.search(r'timing_type : "([^"]+)"', arc)[1]
        if kind in tables or 'related_pin : "CLK"' not in arc:
            raise ValueError("unexpected launch constraint")
        tables[kind] = {
            edge: " ".join(table.replace(chr(92), "").split())
            for edge, table in re.findall(r'(fall|rise)_constraint \("[^"]+"\) \{([^}]+)\}', arc)
        }
    if set(tables) != set(spec["dfxtp_1"]) or any(len(row) != 2 for row in tables.values()):
        raise ValueError("missing launch constraint")
    return dict(file=spec["file"], sha256=spec["sha256"], dfxtp_2=tables)


def budget(bank, measured):
    """Apply the registered tile's guards to the Liberty limits for both DFF sizes."""
    data, clock = measured["data_slew"], measured["clock_slew"]
    if bank != "launch":
        return liberty.capture(data, clock)
    ds, cs = liberty.ceiling(data), liberty.ceiling(clock)
    tables = json.loads((HERE / "launch-limits.json").read_bytes())["dfxtp_2"]

    def worst(kind):
        return ceil(max(0, *(bound(v, ds, cs) for v in tables[kind].values())))

    return dict(
        data_slew=ds, clock_slew=cs,
        setup=worst("setup_rising") + 44,
        hold=worst("hold_rising") + 38,
        high=ceil(bound(tables["min_pulse_width"]["rise"], None, cs)) + 26,
        low=ceil(bound(tables["min_pulse_width"]["fall"], None, cs)) + 26,
    )


def full_slews(time, volts):
    """Pair 20–80% crossings through glitches on combinational D nets.

    A return to the starting band cancels a partial excursion. The separate
    10/90% test still ends the usable setup or hold interval at that glitch.
    """
    changes = sorted(
        (t, threshold, level)
        for threshold in (0.2, 0.8)
        for t, level in transitions(trace.edges(time, volts, threshold * VDD))
    )
    result = []
    start = None
    for t, threshold, level in changes:
        if (threshold == 0.2 and level) or (threshold == 0.8 and not level):
            start = (t, level)
        else:
            if start and start[1] == level:
                result.append(round(t - start[0], 3))
            start = None
    return result


def check_clock(time, volts, roots):
    marks = trace.edges(time, volts, VDD/2)
    for level in (0.1, 0.5, 0.9):
        events = transitions(trace.edges(time, volts, level * VDD))
        if [v for t, v in events] != [1, 0] * len(roots):
            raise ValueError("missing or extra clock crossing")
    rising = marks["rise_ps"]
    delay = [t - r for t, r in zip(rising, roots, strict=True)]
    if min(delay) <= 0 or max(delay) >= 0.9 * (roots[1] - roots[0]):
        raise ValueError("clock outside the sampling interval")
    return rising, dict(
        high=trace.widths(marks),
        low=[a - b for a, b in zip(rising[1:], marks["fall_ps"][:-1], strict=True)],
        clock_slew=slews(time, volts, VDD),
        latency=delay,
    )


def timing(measured, bank):
    limits = budget(bank, measured)
    return dict(measured_ps=measured, budget_ps=limits,
                margin_ps={k: round(measured[k][0] - limits[k], 3)
                           for k in ("setup", "hold", "high", "low")})


def observe(time, signals, flops, meta, *, widths=WIDTH, internal_at_next=False,
            timing_check=timing):
    source = meta["source"]
    roots = replay.roots(meta)
    depths = {bank: j for j, bank in enumerate(widths)}
    latency = depths["result"]
    period = source["period_ps"]
    root = trace.edges(time, signals["clk"], VDD/2)
    if root["rise_ps"] != roots or trace.widths(root) != [meta["high_ps"]] * len(roots):
        raise ValueError("wrong clock stimulus")
    for bit in range(64):
        levels = [w >> bit & 1 for w in source["words"]]
        want = [(r + meta["data_offset_ps"], x) for r, x, y in
                zip(roots[1:], levels[1:], levels[:-1], strict=True) if x != y]
        values = signals[f"ext{bit}"]
        if (band(time, values, roots[0], VDD)[0] != levels[0]
                or transitions(trace.edges(time, values, VDD/2)) != want):
            raise ValueError(f"wrong input {bit}")
    words = source["words"][:-latency]
    expected = [run.graph.reference("tile", w) for w in words]
    reads = [r + 0.9 * period for r in roots]
    actual, starts, ends = [0] * len(words), roots[latency:], [time[-1]] * len(words)
    midpoints = {bank: [0] * len(words) for bank in widths if bank not in ("launch", "result")}
    counts, toggles = Counter(), Counter()
    early_misses = Counter()
    unsettled = []
    worst = {k: {} for k in widths}
    metrics = {bank: defaultdict(list) for bank in widths}
    kinds = {}
    for name, ff in flops.items():
        bank, bit = ff["bank"], ff["bit"]
        depth, m = depths[bank], metrics[bank]
        if kinds.setdefault(bank, ff["cell"]) != ff["cell"]:
            raise ValueError(f"mixed register models in {bank}")
        clocks, clock_metrics = check_clock(time, signals[ff["clk"]], roots)
        # The internal Q pins have no external read strobe. At the next
        # local sampling edge they must still hold the preceding value.
        next_edge = internal_at_next and bank != "result"
        q_reads = clocks[1:] + [clocks[-1] + period] if next_edge else reads
        for key, values in clock_metrics.items():
            m[key].extend(values)
        data, q = signals[ff["d"]], signals[ff["q"]]
        m["data_slew"].extend(full_slews(time, data))
        levels = ff["expected"] + [ff["expected"][-1]] * (latency - depth)
        for j, value in enumerate(levels):
            edge = clocks[j + depth]
            dval, a, b = band(time, data, edge, VDD)
            qval, _, _ = band(time, q, q_reads[j + depth], VDD)
            if next_edge and band(time, q, reads[j + depth], VDD)[0] != value:
                early_misses[bank] += 1
            if internal_at_next and qval is None:
                # Retain rail misses as a veto even if both samples have
                # the correct logic level. Continue to check downstream D.
                stamp = q_reads[j + depth]
                i = bisect_left(time, stamp)
                pair = [q[i - 1], q[i]]
                if all((x > VDD/2) == value for x in pair):
                    unsettled.append(dict(instance=name, bank=bank, bit=bit, launch=j,
                                          read_ps=round(stamp, 3), expected=value,
                                          volts=[round(x, 7) for x in pair]))
                    qval = value
            if value != dval or value != qval:
                raise ValueError(f"{name} launch {j} expected {value}, D={dval}, Q={qval}")
            m["setup"].append(edge - a)
            m["hold"].append(b - edge)
            if internal_at_next:
                for field in ("setup", "hold"):
                    slack = round(m[field][-1], 3)
                    if field not in worst[bank] or slack < worst[bank][field]["available_ps"]:
                        worst[bank][field] = dict(
                            instance=name, bit=bit, launch=j, clock_ps=edge,
                            valid_ps=[round(a, 3), round(b, 3)], available_ps=slack,
                        )
            counts[bank] += 1
            if bank in midpoints and j < len(words):
                midpoints[bank][j] |= qval << bit
        changes = check_changes(name, trace.edges(time, q, VDD/2), levels, clocks[depth:], q_reads[depth:])
        toggles[bank] += len(changes)
        if bank == "result":
            port = signals[f"out{bit}"]
            check_changes(f"out{bit}", trace.edges(time, port, VDD/2), levels, clocks[latency:], reads[latency:])
            for j, read in enumerate(reads[latency:]):
                value, a, b = band(time, port, read, VDD)
                if value != levels[j]:
                    raise ValueError(f"bad output port {bit} at launch {j}")
                actual[j] |= value << bit
                starts[j] = max(starts[j], a, clocks[j + latency])
                ends[j] = min(ends[j], b)
    if actual != expected:
        raise ValueError("wrong matrix product")
    banks = {k: timing_check({field: span(v) for field, v in metric.items()},
                             "launch" if kinds[k] == "dfxtp_2" else "result")
             for k, metric in metrics.items()}
    packed = {k: [f"{v:0{(widths[k]+3)//4}x}" for v in seq] for k, seq in midpoints.items()}
    result = dict(
        checks=counts, q_transitions=toggles, banks=banks,
        read_ps=reads[latency] - roots[0], words=actual, midpoint_hex=packed.get("midpoint", packed),
        common_ps=[
            round(max(a - roots[j] for j, a in enumerate(starts)), 3),
            round(min(b - roots[j] for j, b in enumerate(ends)), 3),
        ],
    )
    if internal_at_next:
        result["early_internal_misses"] = dict(early_misses)
        result["unsettled_q"] = unsettled
        result["tightest_data"] = worst
    return result


def validate(row):
    control = json.loads(ARCHIVE.read_bytes())
    source = row["source"]
    period = source["period_ps"]
    words = registered.operands("tile")
    annotation = row["annotation"]
    if (annotation["route_sha256"] != pipe.ROUTE_SHA or row["trial_sha256"] != control["trial_sha256"]
            or control["stage_widths"] != list(WIDTH.values()) or control["exit_code"] != 0
            or row["area_um2"] != control["area_um2"] or period < control["cases"]["tt_2385"]["period_ps"]
            or source != dict(words=words + [words[-1]] * 2, period_ps=period, rise_ps=200,
                              stop_ps=200 + 7 * period + max(period + 100, 2600))
            or row["high_ps"] != period/2 or annotation["cells"] != sum(annotation["counts"].values())
            or annotation["counts"]["dfxtp_1"] != 124 or annotation["counts"]["dfxtp_2"] != 64
            or min(annotation[k] for k in ("resistors", "ground_caps", "coupling_caps")) <= 0):
        raise ValueError("unexpected pipeline route or schedule")
    output = row["output"]
    first, last = output["common_ps"]
    if (output["words"] != [run.graph.reference("tile", w) for w in words]
            or output["read_ps"] != 2*period + 0.9*period or not first < output["read_ps"] < last
            or output["checks"] != {k: width * (8 - DEPTH[k]) for k, width in WIDTH.items()}):
        raise ValueError("wrong registered results")
    mid = [int(v, 16) for v in output["midpoint_hex"]]
    if len(mid) != len(words) or mid[-2] != mid[-1] or not all(0 <= x < 2**84 for x in mid):
        raise ValueError("wrong midpoint stream")
    for bank, stream in (("launch", words), ("midpoint", mid), ("result", output["words"])):
        if output["q_transitions"][bank] != sum((a ^ b).bit_count() for a, b in zip(stream, stream[1:])):
            raise ValueError(f"wrong Q transition count for {bank}")
        measured = output["banks"][bank]
        if (measured != timing(measured["measured_ps"], bank)
                or min(measured["margin_ps"].values()) < 0):
            raise ValueError(f"invalid timing for {bank}")


def collect(work, out, period):
    with TemporaryDirectory(dir=out) as tmp:
        path = Path(tmp)
        model = "sky130_fd_sc_hd__clkinv_1.spice"
        shutil.copyfile(work / model, path / model)
        deck, flops, row = pipe.circuit(path, period)
        files = {k: hd.digest(path / k) for k in ("models.spice", "hd.spice", "dummy.spice")}
        if ((work / "run.sp").read_text() != deck
                or files != {k: hd.digest(work / k) for k in files}):
            raise ValueError("different pipeline deck or model")
    log = (work / "run.log").read_text()
    if re.search("warning|error|abort", log, re.I):
        raise ValueError("ngspice diagnostics in run.log")
    trial = pipe.ROUTE / "trial.json"
    time, signals = trace.read_raw(work / "trace.raw", row["source"]["stop_ps"])
    result = observe(time, signals, flops, row)
    row.update(
        area_um2=json.loads(trial.read_bytes())["area_um2"], trial_sha256=hd.digest(trial),
        deck_sha256=hd.digest(work / "run.sp"), includes_sha256=files, samples=len(time),
        samples_sha256=trace.payload_sha256(work / "trace.raw"),
        ngspice=re.search(r"(ngspice-\S+) done", log)[1], output=result,
    )
    validate(row)
    return row, time, signals["i(vdd)"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=launch_tables.__doc__)
    parser.add_argument("library", type=Path)
    print(json.dumps(launch_tables(parser.parse_args().library), indent=2))
