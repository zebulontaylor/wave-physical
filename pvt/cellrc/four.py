"""Probe the routed four-tap sensor with extracted SKY130 HD cells."""

import argparse
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass
import csv
from io import StringIO
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from pvt.analog import monitor
from pvt.cellrc.extract import BUILD, HERE, ROOT
from pvt.cellrc.sweep import run_name
from pvt.monitor import check
from surfing.reference import hd
from surfing.tile import run, trace

HOLD = check.HOLD_CYCLES
PERIOD = check.REFERENCE_PS
ROUTE = ROOT / "build/pvt/monitor/tap4b"
TABLES = ROOT.parent / "wave-eda/calibration/pvt"
DESIGNS = {"tile_cm3100": "table.json", "binary_dot": "binary_dot.json"}
VIEWS = ("monitor.spice", "delay.spice")
TAPS = ("line15", "line20", "line28", "line35")
LEAVES = ("clknet_1_0__leaf_clk", "clknet_1_1__leaf_clk")
ORDER = ("ss_n40C_1v40", "tt_025C_1v80", "ff_n40C_1v95", "ss_n40C_1v60", "ss_n40C_1v44")

EXTRA = {"ss_n40C_1v52": dict(process="ss", temperature_c=-40, voltage_v=1.52),
         "ff_n40C_1v85": dict(process="ff", temperature_c=-40, voltage_v=1.85)}


@dataclass(frozen=True)
class Layout:
    views: tuple[str, ...]
    taps: tuple[str, ...]
    capture: tuple[str, ...]
    launch: str
    inventory: dict[str, int]
    tables: dict[str, Path]
    ff_gminsteps: int | None = None

    @property
    def leaves(self):
        return tuple(dict.fromkeys((*self.capture, self.launch)))


SHORT = Layout(VIEWS, TAPS, (LEAVES[0], LEAVES[0], LEAVES[1], LEAVES[1]), LEAVES[1],
               {"dfxtp_1": 5, "clkbuf_4": 4, "inv_1": 12, "dlygate4sd3_1": 21,
                "dlymetal6s4s_1": 1, "dlymetal6s6s_1": 1},
               {design: TABLES / name for design, name in DESIGNS.items()}, ff_gminsteps=0)


def stage(dest, process, layout=SHORT):
    hd.stage(dest, process)
    cards = [hd.hvt_models(process), *((HERE / name).read_text() for name in layout.views)]
    if process == "ff" and layout.ff_gminsteps is not None:
        cards.append(f".option gminsteps={layout.ff_gminsteps}\n")
    (dest / "hd.spice").write_text("\n".join(cards))


def circuit(base, layout=SHORT):
    report = json.loads((base / "bounds.json").read_text())
    for table in layout.tables.values():
        if hd.digest(base / "bounds.json") != json.loads(table.read_text())["sha256"]["taps"]:
            raise ValueError("preset table built for a different sensor")
    route = base / "route/pvt_sensor_wave"
    for name in ("routed.v", "routed.spef"):
        if hd.digest(route / name) != report["sha256"][name]:
            raise ValueError(f"changed {name}")
    ports = {cell: pins.split() for name in layout.views for cell, pins in re.findall(
        r"^\.subckt (\w+) (.*)$", (HERE / name).read_text(), re.M)}
    spef = (route / "routed.spef").read_text()
    if "*C_UNIT 1 PF" not in spef or '"PIN_CAP NONE"' not in spef:
        raise ValueError("expected pF SPEF without pin capacitance")
    mapping = dict(re.findall(r"^\*(\d+) (\S+)$", spef, re.M))
    caps = {mapping[i]: float(c) for i, c in re.findall(r"^\*D_NET \*(\d+) (\S+)$", spef, re.M)}
    design = (route / "routed.v").read_text()
    lines, nets, counts = [], set(), Counter()

    def signal(net):
        return net.replace("[", "").replace("]", "")

    for kind, inst, body in re.findall(hd.PREFIX + r"(\w+) (\w+) \(([^;]*)\);", design):
        pins = dict(re.findall(r"\.(\w+)\((\S+?)\)", body))
        nets.update(pins.values())
        counts[kind] += 1
        if inst == "clkload0":
            pins["X"] = "dummy"
        if kind == "dfxtp_1":
            i = int(inst[-1]) if inst.startswith("sample") else None
            expected = (("probe", "line0", layout.launch) if i is None
                        else (layout.taps[i], f"taps{i}", layout.capture[i]))
            if tuple(signal(pins[k]) for k in ("D", "Q", "CLK")) != expected:
                raise ValueError(f"unexpected register placement at {inst}")
        pins.update(monitor.POWER)
        if pins.keys() != set(ports[kind]):
            raise ValueError(f"unexpected pins on {inst}")
        args = " ".join(signal(pins[k]) for k in ports[kind])
        lines.append(f"X{inst} {args} {kind}")
    if counts != layout.inventory or nets != caps.keys():
        raise ValueError("unexpected monitor inventory or SPEF coverage")
    lines += [f"Cwire{i} {signal(net)} 0 {cap}p" for i, (net, cap) in enumerate(caps.items()) if cap]
    return lines


def deck(lines, point, step, pairs, layout=SHORT):
    vdd = point["voltage_v"]
    stop = (2*pairs+1)*HOLD*PERIOD
    width = HOLD*PERIOD
    nodes = ["clk", *layout.leaves, "line0", *layout.taps, *(f"taps{i}" for i in range(4))]
    text = ["Four-tap PVT sensor", ".option scale=1u klu", f'.temp {point["temperature_c"]}',
            ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
            '.include "../models.spice"', '.include "../hd.spice"', f"Vdd vdd 0 {vdd}",
            f"Vclk clk 0 PULSE(0 {vdd} 450p 100p 100p 4900p {PERIOD}p)",
            f"Vprobe probe 0 PULSE(0 {vdd} {width+450-PERIOD//2}p 100p 100p {width-100}p {2*width}p)",
            *lines, *(f"Cout{i} taps{i} 0 3f" for i in range(4)),
            ".save "+" ".join(f"v({n})" for n in nodes), ".control", "set num_threads=1",
            f"tran {step}p {stop}p 0 {step}p", "write trace.raw all", "rusage all", "quit",
            ".endc", ".end", ""]
    return "\n".join(text), stop


def measure(path, stop, supply, pairs, layout=SHORT):
    t, values = trace.read_raw(path / "trace.raw", stop)
    half = {name: trace.edges(t, v, .5*supply) for name, v in values.items()}
    root = half["clk"]["rise_ps"]
    if root != [500 + PERIOD*i for i in range((2*pairs+1)*HOLD)]:
        raise ValueError("missing reference edge")
    for leaf in layout.leaves:
        clock = half[leaf]["rise_ps"]
        if len(clock) != len(root) or any(not 0 < c-r < PERIOD/2 for c, r in zip(clock, root)):
            raise ValueError(f"unexpected clock at {leaf}")
    events = []
    for n in range(2*pairs):
        edge, lo, hi = ("rise_ps", .1, .9) if n % 2 == 0 else ("fall_ps", .9, .1)
        i = (n+1)*HOLD
        probes = []
        for j, pin in enumerate(layout.taps):
            q = f"taps{j}"
            clk = half[layout.capture[j]]["rise_ps"]
            if monitor.read_bit(t, values[q], root[i-1], supply) != str(n % 2):
                raise ValueError(f"unsettled state before probe {n} on {q}")

            def window(wave):
                return [x for x in wave[edge] if clk[i] < x < clk[i+HOLD-1]]

            launch, = window(half["line0"])
            d, = window(half[pin])
            change, = window(half[q])
            start = min(window(trace.edges(t, values[pin], lo*supply)))
            end = max(window(trace.edges(t, values[pin], hi*supply)))
            ready = max(window(trace.edges(t, values[q], hi*supply)))
            k = bisect_right(clk, change) - i - 1
            if not (launch < d < change and 1 <= k <= HOLD-2):
                raise ValueError(f"unordered launch, D and Q at {q} on probe {n}")
            reads = "".join(monitor.read_bit(t, values[q], root[i+k_read+1], supply)
                            for k_read in range(1, HOLD-2))
            stamps = dict(delay_ps=d, start_ps=start, end_ps=end, q_ps=change, q_ready_ps=ready,
                          prev_ps=clk[i+k-1], next_ps=clk[i+k], read_ps=root[i+k+1])
            probes.append(dict(k=k, reads=reads, **{s: round(x-clk[i], 3) for s, x in stamps.items()}))
        events.append(probes)
    return events


def decode(events, entries):
    """Intersect compatible rows at every read, including both polarities of every pair."""
    if len(events) not in (2, 4):
        raise ValueError("expected one or two rising and falling probe pairs")
    matches = []
    for entry in entries:
        if all(event["reads"] == str(i % 2)*(k-1) + str(1-i % 2)*(HOLD-2-k)
               for i, taps in enumerate(events)
               for event, k in zip(taps, entry["counts"], strict=True)):
            matches.append(entry)
    return matches[0] if len(matches) == 1 else None


def classify(events, entries):
    """Compare complemented falling reads with rising reads, regardless of D timing."""
    normalized = [tuple(event["reads"].translate(str.maketrans("01", "10")) if i % 2
                        else event["reads"] for event in taps) for i, taps in enumerate(events)]
    if any("X" in bits for probe in normalized for bits in probe):
        return "unknown"
    if len(set(normalized)) > 1:
        return "disagree"
    return "match" if decode(events, entries) else "no row"


def run_point(folder, name, point, step, pairs, lines, layout=SHORT):
    dest = folder / f"{name}_{step}_{pairs}"
    source, stop = deck(lines, point, step, pairs, layout)
    if dest.exists():
        if (dest / "run.sp").read_text() != source:
            raise ValueError(f"changed stimulus at {dest}")
    else:
        dest.mkdir()
        (dest / "run.sp").write_text(source)
        run.simulate(dest)
    log = (dest / "run.log").read_text()
    if any(word in log.lower() for word in ("warning", "error", "aborted")):
        raise ValueError(f"check {dest}/run.log")
    events = measure(dest, stop, point["voltage_v"], pairs, layout)
    result = dict(corner=name, step_ps=step, pairs=pairs, events=events,
                  simulator=re.search(r"(ngspice-\S+) done", log)[1],
                  deck_sha256=hd.digest(dest/"run.sp"), trace_sha256=trace.payload_sha256(dest/"trace.raw"),
                  model_sha256={p: hd.digest(folder/p) for p in ("models.spice", "hd.spice")})
    raw = json.dumps(result, indent=2)+"\n"
    saved = dest / "events.json"
    if saved.exists() and saved.read_text() != raw:
        raise ValueError(f"changed events in {dest}")
    saved.write_text(raw)
    return result


def simulate(folder, cases, base=ROUTE, layout=SHORT):
    points = json.loads(check.MANIFEST.read_text())["corners"] | EXTRA
    lines = circuit(base, layout)
    staged = set()
    results = []
    for name, step, pairs in cases:
        point = points[name]
        process = point["process"]
        if process not in staged:
            stage(folder/process, process, layout)
            staged.add(process)
        print(name, step, pairs, flush=True)
        result = run_point(folder/process, name, point, step, pairs, lines, layout)
        results.append(result)
        print([[event["k"] for event in row] for row in result["events"]], flush=True)
    return results


def inputs(bounds, layout=SHORT):
    tables = {}
    report = json.loads(bounds.read_text())
    for design, table in layout.tables.items():
        data = json.loads(table.read_text())
        path = HERE.parent / "datapath" / (design + ".json")
        expected = {"datapath": hd.digest(path), "taps": hd.digest(bounds)}
        if "variation" in data["sha256"]:
            source = ROOT.parent / "wave-eda/variation/pvt" / f"{design}.json"
            expected["variation"] = hd.digest(source)
        if (not data["feasible"] or data["design"] != design or data["sha256"] != expected
                or data["reference_ps"] != PERIOD or data["hold_cycles"] != HOLD):
            raise ValueError(f"stale table for {design}")
        tables[design] = hd.digest(table)
    pins = ROOT.parent / "wave-array/calibration/pvt"
    files = [pins / "wave_clock_pvt.sv", pins / "pvt_decode.sv"]
    models = {path: digest for path, digest in monitor.inputs()["inputs_sha256"].items()
              if path.startswith("wave-physical/surfing/")}
    return dict(**check.config(), tables_sha256=tables, bounds_sha256=hd.digest(bounds),
                route_sha256={k: report["sha256"][k] for k in ("routed.v", "routed.spef")},
                views_sha256={name: hd.digest(HERE / name) for name in layout.views}, ff_gminsteps=layout.ff_gminsteps,
                intermediate=EXTRA, inputs_sha256=models | {
                    str(p.relative_to(ROOT.parent)): hd.digest(p) for p in files})


def summarize(record, layout=SHORT):
    name, events = record["corner"], record["events"]
    if len(events) != 2*record["pairs"] or any(len(e) != 4 for e in events):
        raise ValueError(f"incomplete observations in {name}")
    guards, spare = [], []
    for i, taps in enumerate(events):
        for tap, e in enumerate(taps):
            k = e["k"]
            old, new = str(i % 2), str(1-i % 2)
            if not (type(k) is int and 1 <= k <= HOLD-2 and len(e["reads"]) == HOLD-3
                    and e["reads"][:k-1] == old*(k-1)
                    and e["reads"][k-1:k] in (new, "X" if k <= HOLD-3 else "")
                    and e["reads"][k:] == new*(HOLD-3-k)
                    and 0 < e["start_ps"] < e["delay_ps"] < e["end_ps"]
                    and (e["q_ready_ps"] < e["read_ps"] or "X" in e["reads"])
                    and (k+.5)*PERIOD < e["read_ps"] < (k+1)*PERIOD
                    and e["delay_ps"] < e["q_ps"] < e["q_ready_ps"]
                    and e["prev_ps"] < e["next_ps"] < e["q_ps"]
                    and abs(e["next_ps"] - k*PERIOD) < PERIOD/2
                    and abs(e["prev_ps"] - (k-1)*PERIOD) < PERIOD/2):
                raise ValueError(f"inconsistent edges on {name} probe {i} tap {tap}")
            guards.extend([e["start_ps"]-e["prev_ps"]-(k-1)*check.PERIOD_ERROR_PS,
                           e["next_ps"]-e["end_ps"]-k*check.PERIOD_ERROR_PS])
            spare.append(e["read_ps"]-e["q_ready_ps"])
    row = {"corner": name, "step_ps": record["step_ps"], "pairs": record["pairs"],
           "capture_indices": " ".join("".join(str(e["k"]) for e in taps) for taps in events),
           "d_guard_ps": round(min(guards)-check.UNCERTAINTY_PS, 1),
           "q_spare_ps": round(min(spare), 1)}
    for design, path in layout.tables.items():
        table = json.loads(path.read_text())
        counts = table["corners"][name]["counts"] if name not in EXTRA else []
        selected = decode(events, table["entries"])
        grid = json.loads((HERE.parent / "datapath" / (design + ".json")).read_text())
        period = selected["period_ps"] if selected else None
        for field, value in (("sta_counts", "".join(map(str, counts))),
                             ("history", classify(events, table["entries"]))):
            if row.setdefault(field, value) != value:
                raise ValueError(f"preset tables disagree on {field}")
        row[design+"_code"] = selected["clk_code"] if selected else 0
        row[design+"_ps"] = period
        row[design+"_grid"] = ("no match" if not selected else
                               "no library" if name in EXTRA else
                               "inside" if period in grid["corners"][name]["grid_ps"] else "outside")
    return row


def csv_text(records, layout=SHORT):
    rows = [summarize(record, layout) for record in records]
    stream = StringIO()
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue()


CASES = [(corner, 40, 1) for corner in ORDER]
INTERMEDIATE = [(corner, 40, 1) for corner in EXTRA]
REFINE = [("ss_n40C_1v40", 20, 1), ("ss_n40C_1v52", 20, 1)]


def write_results(folder, records, metadata, layout=SHORT):
    if len(records) != len(CASES) + len(INTERMEDIATE) + len(REFINE):
        raise ValueError("incomplete or extra four-tap scenarios")
    start = 0
    for name, cases in (("four", CASES), ("intermediate", INTERMEDIATE), ("four_refine", REFINE)):
        subset = records[start:start+len(cases)]
        if [(r["corner"], r["step_ps"], r["pairs"]) for r in subset] != cases:
            raise ValueError(f"unexpected {name} scenarios")
        (folder / f"{name}.csv").write_text(csv_text(subset, layout))
        start += len(cases)
    (folder / "four.json").write_text(json.dumps(dict(**metadata, records=records), indent=2)+"\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", type=run_name, help="new directory name inside build/pvt/cellrc")
    parser.add_argument("--route", type=Path, default=ROUTE)
    args = parser.parse_args()
    folder = BUILD / args.name
    folder.mkdir(parents=True)
    metadata = inputs(args.route / "bounds.json")
    records = simulate(folder, CASES + INTERMEDIATE + REFINE, args.route)
    write_results(folder, records, metadata)


if __name__ == "__main__":
    main()
