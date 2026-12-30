"""Check the complete TT control clock tree and all valid D/Q and output intervals."""

from collections import defaultdict
from math import ceil
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from surfing.compile_io import clocking
from surfing.fec.streams import read
from surfing.matched_power import deep_limits, measure
from surfing.readout import replay
from surfing.reference import hd
from surfing.reference.measure import band
from surfing.registered_pvt import limits
from surfing.root_drive.drive import clocks
from surfing.sync.check import check_changes, slews, transitions
from surfing.tile import trace
from surfing.tile.measure import span
from . import deck, liberty

VDD = 1.8
GUARD = 20


def clock_masks(row):
    spec = read(Path(clocking.__file__).with_name("clock_limits.json"))["tt"]
    extra = read(liberty.FILE)
    if not spec["sha256"] == limits.SOURCES["tt"]["sha256"] == extra["sha256"]:
        raise ValueError("wrong TT Liberty")
    cap = spec["pin_ff"] | {k: r["pin_ff"] for k, r in extra["cells"].items()} | {"diode_2": .68}
    groups = {}
    for name, net in row["annotation"]["clock"].items():
        driver = net["driver"]
        load = net["wire_ff"] + sum(cap[k] for k in net["sinks"].values())
        limit = spec["limit_ff"][driver] if driver else None
        groups[name] = dict(load_ff=round(load, 6), limit_ff=limit)
    return dict(nets=groups, max_slew_ps=min(spec["max_slew_ps"],
                                             *(r["slew_ps"] for r in extra["cells"].values())))


def timing(metrics, stage, period, *, wide=False):
    """Use the registered compiler's slew, pulse, uncertainty and drift bounds."""
    data, clock = metrics["data_slew"], metrics["clock_slew"]
    ds, cs = limits.ceiling(data), limits.ceiling(clock)
    cell = read(liberty.FILE)["dfxtp_4"] if wide else limits.tables("tt")["dfxtp_1"]
    interval = ceil(5 + period/1000)
    if ds <= 500 and not wide:
        budget = limits.capture("tt", data, clock, period, stage)
    else:
        budget = dict(data_slew=ds, clock_slew=cs, **limits.widths(cell, clock, clock, period))
        for key, extra in (("setup", stage+1), ("hold", stage)):
            arcs = cell[key+"_rising"].values()
            arc = max(0, *(deep_limits.data_bound(table, ds, cs) for table in arcs))
            budget[key] = ceil(arc) + GUARD + extra*interval
    if stage == 0:
        budget["hold"] += interval
    margins = {k: round(metrics[k][0]-budget[k], 3) for k in ("setup", "hold", "high", "low")}
    return dict(measured_ps=metrics, budget_ps=budget, margin_ps=margins)


def audit(row, ff, t, s):
    src = row["source"]
    period, words = src["period_ps"], src["words"]
    depth, drain = row["cycles"], len(words)-row["useful"]
    roots = replay.roots(row)
    reads = [r + .9*period for r in roots]
    ports = [f"out{i}" for i in range(10)]
    clk = trace.edges(t, s["clk"], VDD/2)
    if (clk["rise_ps"] != roots or trace.widths(clk) != [period/2]*len(words)
            or span(slews(t, s["clk"], VDD)) != [48, 48]):
        raise ValueError("wrong external clock")
    for i in range(row["annotation"]["widths"]["launch"]):
        signal = s[f"ext{i}"]
        vals = [w >> i & 1 for w in words]
        events = [(r+row["data_offset_ps"], b) for r, a, b in zip(roots[1:], vals, vals[1:]) if a != b]
        if (band(t, signal, roots[0], VDD)[0] != vals[0] or transitions(trace.edges(t, signal, .9)) != events
                or any(abs(v-48) > .001 for v in slews(t, signal, VDD))):
            raise ValueError("wrong held input or ramp")
    tree = row["annotation"]["clock"]
    groups = {"root": ["clk"], "outputs": [n["pin"] for n in tree.values() if n["driver"]],
              "sinks": [p for n in tree.values() for p in n["sinks"]]}
    masks = clock_masks(row)
    waveforms = {k: clocks(row, t, s, p) for k, p in groups.items()}
    errors = {}
    for net, spec in masks["nets"].items():
        if spec["limit_ff"] and spec["load_ff"] > spec["limit_ff"]:
            errors["load/"+net] = spec
    for key, m in waveforms.items():
        if m["bad_crossings"] or max(m["rise_slew_ps"]+m["fall_slew_ps"]) > masks["max_slew_ps"]:
            errors["clock/"+key] = "clock crossing or slew"
    report = {}
    for stage, name in enumerate(deck.banks(row["name"])):
        members = {k: f for k, f in ff.items() if f["bank"] == name}
        intervals = reads[stage:]
        expected = [0]*len(intervals)
        metrics = defaultdict(list)
        tightest = {}
        toggles = 0
        for instance, f in members.items():
            d, q = s[f["d"]], s[f["q"]]
            edges, slopes = measure.check_clock(t, s[f["clk"]], roots)
            for key, values in slopes.items():
                metrics[key].extend(values)
            metrics["data_slew"].extend(measure.full_slews(t, d))
            levels = f["expected"] + [f["expected"][-1]]*(drain-stage)
            for j, (edge, read_ps, level) in enumerate(zip(edges[stage:], intervals, levels, strict=True)):
                expected[j] |= level << f["bit"]
                actual, start, end = band(t, d, edge, VDD)
                got = band(t, q, read_ps, VDD)[0]
                if actual != level or got != level:
                    errors[f"level/{instance}/{j}"] = dict(expected=level, d=actual, q=got)
                for key, dt in (("setup", edge-start), ("hold", end-edge)):
                    metrics[key].append(dt)
                    if key not in tightest or round(dt, 3) < tightest[key]["ps"]:
                        tightest[key] = dict(instance=instance, bit=f["bit"], launch=j,
                                             clk_ps=edge, band_ps=[round(start, 3), round(end, 3)],
                                             ps=round(dt, 3))
            try:
                toggles += len(check_changes(instance, trace.edges(t, q, VDD/2), levels, edges[stage:], intervals))
            except ValueError as exc:
                errors["changes/"+instance] = str(exc)
        spans = {k: span(v) for k, v in metrics.items()}
        bounds = timing(spans, stage, period, wide=stage == 0 and row["name"] in deck.WIDE)
        if min(bounds["margin_ps"].values()) < 0:
            errors["timing/"+name] = {k: v for k, v in bounds["margin_ps"].items() if v < 0}
        report[name] = dict(**bounds, tightest=tightest, expected=expected, toggles=toggles,
                            checks=len(members)*len(intervals))
    returned = report["result"]["expected"]
    if returned[:deck.USEFUL] != row["expected"]:
        raise ValueError("wrong result sequence")
    left, right = [], []
    for i, port in enumerate(ports):
        levels = [v >> i & 1 for v in returned]
        try:
            check_changes(port, trace.edges(t, s[port], .9), levels, roots[depth:], reads[depth:])
        except ValueError as exc:
            errors["changes/"+port] = str(exc)
        for j, (read_ps, expected) in enumerate(zip(reads[depth:], levels, strict=True)):
            got, a, b = band(t, s[port], read_ps, VDD)
            if got != expected or a > read_ps-GUARD or b < read_ps+GUARD:
                errors[f"guard/{port}/{j}"] = dict(level=got, expected=expected, start=a, stop=b)
            left.append(max(roots[j+depth], a) - roots[j])
            right.append(b-roots[j])
    return dict(clock_masks=masks, clocks=waveforms, banks=report, errors=errors, passed=not errors,
                read_ps=round(reads[depth]-roots[0], 3), common_ps=[round(max(left), 3), round(min(right), 3)])


def collect(work, name, period, phase):
    with TemporaryDirectory(dir=work) as tmp:
        fresh = Path(tmp)
        for path in work.glob("sky130*.spice"):
            shutil.copyfile(path, fresh/path.name)
        text, ff, row = deck.circuit(fresh, name, period, phase)
        files = ["hd.spice", "models.spice"] + (["forney.spice"] if name.startswith("pow3") else [])
        hashes = {k: hd.digest(fresh/k) for k in files}
        if text != (work/"run.sp").read_text() or hashes != {k: hd.digest(work/k) for k in files}:
            raise ValueError("different simulated deck or cells")
    log = (work/"run.log").read_text()
    raw = work/"trace.raw"
    with raw.open("rb") as f:
        simulator = re.search(rb"ngspice-[\d.]+", f.read(512))[0].decode()
    t, s = trace.read_raw(raw, row["source"]["stop_ps"])
    if (re.search("warning|error|abort", log, re.I)
            or re.findall(r"no\. of data rows\s*:\s*(\d+)", log, re.I) != [str(len(t))]
            or len(s) != row["signals"]):
        raise ValueError("ngspice diagnostic or incomplete transient")
    row.update(audit(row, ff, t, s), samples=len(t), samples_sha256=trace.payload_sha256(raw),
               includes_sha256=hashes, deck_sha256=hd.digest(work/"run.sp"), ngspice=simulator)
    return row, t, s["i(vdd)"]
