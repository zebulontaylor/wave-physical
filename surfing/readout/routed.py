"""Attach 32 input latches and ten output flops to a coupled, routed dot product."""

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_rc import dot
from surfing.compact_wire.measure import launch as check_tx
from surfing.readout import connected, replay
from surfing.compact import launch
from surfing.reference import hd
from surfing.reference.measure import band
from surfing.sync.check import slews
from surfing.tile import trace
from surfing.tile.measure import span

PERIOD = 640
HIGH = 303
EXT = -133
REPAIRED_EXT = -143
EARLY_EXT = -163
TIGHT_EXT = -174
RISE = 200
ROUTE = dot.ROUTE.parent / "dot4_inset"
CORE = "dot640_coupled"


def interface(words, repaired, offset, tight=False):
    roots = [RISE + i * PERIOD for i in range(len(words))]
    lines = ['.include "hd.spice"', '.include "latch.spice"', "Vclk clk 0 PWL(0 0"]
    for t in roots:
        lines.append(f"+ {t-40}p 0 {t+40}p 1.8 {t+HIGH-40}p 1.8 {t+HIGH+40}p 0")
    lines[-1] += ")"
    lines.append(".save v(clear)")

    def driver(source, leaf, load, cell="clkbuf_4"):
        lines.extend(
            [
                f"X{leaf} {source} 0 0 vdd vdd {leaf} {cell}",
                f"C{leaf} {leaf} 0 {load}f",
                f".save v({leaf})",
            ]
        )

    driver("clk", "sp0", 3)
    driver("sp0", "sp1", 3, "clkinv_4")
    driver("sp1", "spine", 2, "clkinv_4")
    # Four local clocks serve the input bank.
    for arm in range(4):
        driver("clk", f"lc{arm}", 6)
    for i in range(32):
        lines.extend(
            [
                launch.drive_word(words, i, roots, offset, 80, 1.8),
                f"Xl{i} ext{i} lc{i//8} 0 0 vdd vdd lat{i} dlxtn_1",
                f"Cl{i} lat{i} 0 2f",
            ]
        )
        if repaired:
            lines.extend(
                [
                    f"Xdb{i} lat{i} 0 0 vdd vdd mid{i} clkinv_2",
                    f"Cmid{i} mid{i} 0 2f",
                    f"Xboost{i} mid{i} 0 0 vdd vdd d{i} bufinv_16",
                ]
            )
        else:
            lines.append(f"Xdb{i} lat{i} 0 0 vdd vdd d{i} clkbuf_4")
        lines.extend([f"Cd{i} d{i} 0 2f", f".save v(ext{i}) v(lat{i}) v(d{i})"])
    clocks = []
    for j, pairs in enumerate((((0, 1), (2, 3)), ((4, 5), (6,)), ((7, 8), (9,)))):
        root = f"caproot{j}"
        if tight and j < 2:
            driver("clk", root, 5)
        elif j < 2:
            driver("clk", root, 8 if repaired else 3, "clkinv_2" if repaired else "clkinv_4")
        else:
            driver("clk", "cappa", 5)
            if tight:
                driver("cappa", "capz0", 3, "clkinv_4")
                driver("capz0", "capz1", 3, "clkinv_4")
            driver("capz1" if tight else "cappa", root, 4)
        for k, bits in enumerate(pairs):
            pin = f"cap{j}_{k}"
            source = root
            if j == 2 or tight:
                source = pin + "b"
                driver(root, source, 3 if j == 2 else 1, "clkinv_4")
            driver(source, pin, 2 if len(bits) == 2 else 3.4, "clkinv_4")
            for i in bits:
                lines.extend(
                    [
                        f"Xout{i} {pin} q{i} 0 0 vdd vdd out{i} dfxtp_1",
                        f"Cout{i} out{i} 0 6f",
                        f".save v(out{i})",
                    ]
                )
                clocks.append(pin)
    return lines, clocks


def circuit(*, repaired=False, early=False, tight=False):
    route = ROUTE.parent / "dot4_tight" if tight else ROUTE
    repaired = repaired or tight
    d = dot.dot_design(route, PERIOD, 70, [55, 55, 80, 95, 115], coupled=True)
    baseline = reference(tight)
    if baseline["deck_sha256"] != replay.digest(d["deck"].encode()):
        raise ValueError("unexpected source route")
    src = d["source"]
    words = src["words"] + [src["words"][-1]] * 3
    stop = src["stop_ps"] + 3 * PERIOD
    offset = EARLY_EXT if early else (REPAIRED_EXT if repaired else EXT)
    if tight:
        offset = TIGHT_EXT
    lines, clocks = interface(words, repaired, offset, tight)
    deck = d["deck"]
    start = deck.index("Vclk ")
    end = deck.index("\n", deck.index("Vd31 "))
    root = deck[start:end]
    (clear,) = [s for s in root.splitlines() if s.startswith("Vclear ")]
    deck = deck[:start] + "\n".join(lines + [clear]) + deck[end:]
    deck = deck.replace(f".tran 5p {src['stop_ps']}p", f".tran 5p {stop}p")
    # Move only the original signal-wire port to the output of the powered driver.
    deck = re.sub(r"^([RC]rc\d+) clk ", r"\1 spine ", deck, flags=re.M)
    for i in range(10):
        if deck.count(f"Cq{i} q{i} 0 6f") != 1:
            raise ValueError("unexpected receiver load")
        deck = deck.replace(f"Cq{i} q{i} 0 6f", f"Cq{i} q{i} 0 4f")
    if len(re.findall(r"^[RC]rc\d+ .*\bclk\b", deck, re.M)) or deck.count(f".tran 5p {stop}p") != 1:
        raise ValueError("unexpected terminal wiring")
    return dict(
        d,
        deck=deck,
        source=dict(src, words=words, stop_ps=stop),
        data_offset_ps=offset,
        capture_clocks=clocks,
        capture_q=[f"out{i}" for i in range(10)],
    )


def simulate(dest, *, repaired=False, early=False, tight=False):
    d = circuit(repaired=repaired, early=early, tight=tight)
    dot.stage(d, dest)
    hd.stage(dest, "tt")
    (dest / "latch.spice").write_text(launch.latch())
    dot.simulate(dest)


def capture():
    limits = json.loads((replay.HERE / "routed-limits.json").read_bytes())
    return dict(
        setup=limits["setup_rising"] + 44,
        hold=limits["hold_rising"] + 38,
        high=limits["min_high"] + 26,
        low=limits["min_low"] + 26,
        data_slew=limits["max_data_slew_ps"],
        clock_slew=limits["max_clock_slew_ps"],
    )


def readout(d):
    pairs = [[f"pin_xrx{i}_one", f"pin_xrx{i}_zero"] for i in range(10)]
    return dict(
        d,
        pins=dict(d["pins"], outputs=pairs),
        high_ps=HIGH,
        read_delay_ps=PERIOD + 80,
        capture_budget=capture(),
    )


def area(d):
    cells = ("clkinv_2", "bufinv_16", "dlxtn_1", "clkbuf_4", "clkinv_4", "dfxtp_1")
    counts = Counter(
        line.split()[-1]
        for line in d["deck"].splitlines()
        if line.startswith("X") and line.split()[-1] in cells
    )
    hd_area = json.loads((replay.HERE.parent / "area/hd.json").read_bytes())
    pitch = hd_area["width_um"] * hd_area["height_um"]
    latch_area = json.loads((launch.HERE / "constraints.json").read_bytes())["area_um2"]
    add = {
        cell: round(
            n * (latch_area if cell == "dlxtn_1" else pitch * hd_area["cells"][cell]["sites"]), 4
        )
        for cell, n in counts.items()
    }
    base = d["annotation"]["cell_area_um2"]
    return dict(
        base_um2=base, counts=counts, added_um2=add, total_um2=round(base + sum(add.values()), 4)
    )


def launch_timing(d, t, s):
    words = d["source"]["words"]
    rises, falls, low, delays = [], [], [], []
    data, ext_pre, ext_post, tx_pre, tx_post = [], [], [], [], []
    roots = replay.roots(d)
    for arm in range(4):
        gate = f"lc{arm}"
        edge = trace.edges(t, s[gate], 0.9)
        clocks = edge["rise_ps"]
        slopes = slews(t, s[gate], 1.8)
        if (
            len(slopes) != 2 * len(words)
            or len(trace.widths(edge)) != len(words)
            or min(edge["peak_v"]) < 1.62
        ):
            raise ValueError("wrong launch clock")
        rises.extend(slopes[: len(words)])
        falls.extend(slopes[len(words) :])
        low.extend(a - b for a, b in zip(clocks[1:], edge["fall_ps"][:-1], strict=True))
        delays.extend(a - b for a, b in zip(clocks, roots, strict=True))
        for i in range(8 * arm, 8 * arm + 8):
            expected = [w >> i & 1 for w in words]
            changes = sum(a != b for a, b in zip(expected, expected[1:]))
            src = f"ext{i}"
            signal = f"pin_xtx{i}_d"
            data.extend(slews(t, s[src], 1.8))
            for pin in (src, f"lat{i}", f"d{i}", signal):
                if len(slews(t, s[pin], 1.8)) != changes:
                    raise ValueError(f"unexpected transitions on {pin}")
            pulse = trace.edges(t, s[f"f{d['groups'][i][0]}"], 0.18)
            for want, clk, start, end in zip(
                expected, clocks, pulse["rise_ps"], pulse["fall_ps"], strict=True
            ):
                external, a, b = band(t, s[src], clk, 1.8)
                value, left, right = band(t, s[signal], (start + end) / 2, 1.8)
                if external != want or value != want:
                    raise ValueError("wrong launch bit")
                ext_pre.append(clk - a)
                ext_post.append(b - clk)
                tx_pre.append(start - left)
                tx_post.append(right - end)
    root = trace.edges(t, s["spine"], 0.9)
    spine = [a - b for a, b in zip(root["rise_ps"], roots, strict=True)]
    return dict(
        rise_slew=span(rises),
        fall_slew=span(falls),
        low=span(low),
        delay=span(delays),
        data_slew=span(data),
        ext_pre=span(ext_pre),
        ext_post=span(ext_post),
        tx_pre=span(tx_pre),
        tx_post=span(tx_post),
        spine=span(spine),
        spine_high=span(trace.widths(root)),
    )


def quiet_tail(d, time, signals):
    # Intermediate inverter outputs can be high at rest. Monitor active-high pulses.
    pins = {"clk", *d["capture_clocks"]}
    pins.update(
        name
        for name in signals
        if re.fullmatch(r"(?:[tnf]\d+|b\d+_\d+|spine\d*|lc\d+|pin_xl\d+_gate_n|pin_xg\d+_[abc][tf]|pin_xrx\d+_(?:one|zero))", name)
    )
    last = max(i for pin in pins for i, v in enumerate(signals[pin]) if v > 0.18)
    return dict(pins=len(pins), quiet_ps=round(time[-1] - time[min(last + 1, len(time) - 1)], 3))


def reference(tight):
    key = "tight640_coupled" if tight else CORE
    return json.loads((dot.HERE / "evidence" / (key + ".json")).read_bytes())


def evidence_design(report):
    """Reconstruct the bench interface using the source route's archived dimensions."""
    tight = report["annotation"]["profile"] == "tight"
    core = reference(tight)
    repaired = report["repaired"]
    src = core["source"]
    words = src["words"] + [src["words"][-1]] * 3
    lines, clocks = interface(words, repaired, report["data_offset_ps"], tight)
    d = dict(
        name="dot4",
        pins=dict(q=[f"q{i}" for i in range(10)]),
        source=dict(src, words=words, stop_ps=src["stop_ps"] + 3 * PERIOD),
        annotation=core["annotation"],
        deck="\n".join(lines),
        capture_clocks=clocks,
        capture_q=[f"out{i}" for i in range(10)],
    )
    return readout(d), core


def verify(report, payload):
    rd, core = evidence_design(report)
    libraries = core["includes_sha256"] | {
        k: v
        for k, v in connected.libraries().items()
        if k in ("hd.spice", "latch.spice", "models.spice", "and.spice")
    }
    offsets = (EARLY_EXT, REPAIRED_EXT) if report["repaired"] else (EXT,)
    if rd["annotation"]["profile"] == "tight":
        offsets = (TIGHT_EXT,)
    if (
        report["source"] != rd["source"]
        or report["data_offset_ps"] not in offsets
        or report["interface_sha256"] != replay.digest(rd["deck"].encode())
        or report["ramp_ps"] != 80
        or report["includes_sha256"] != libraries
        or report["events_sha256"] != replay.digest(payload)
        or report["boundary"] != area(rd)
    ):
        raise ValueError("wrong routed interface")
    for key in ("annotation", "coverage", "step_ps", "corner", "supply_v", "temperature_c"):
        if core[key] != report[key]:
            raise ValueError(f"changed {key}")
    if report["launch"] != launch.qualify(report["input"]):
        raise ValueError("wrong launch decision")
    out = connected.read_bank(rd, json.loads(payload), bits=10)
    if report["output"] != out:
        raise ValueError("wrong captured data or margins")
    failures = dict(report["core_errors"])
    for kind in ("launch", "output"):
        if not report[kind]["passed"]:
            failures[kind] = "timing"
    if report["tx"]["failures"]:
        failures["tx"] = len(report["tx"]["failures"])
    if report["tail"]["quiet_ps"] <= 0:
        failures["tail"] = "no quiet time"
    if report["failures"] != failures or report["passed"] != (not failures):
        raise ValueError("wrong timing decision")
    if not report["core_errors"]:
        for family in report["quality"].values():
            if (
                family["groups"] * 9 != family["expected_rises"]
                or family["observed_rises"] != family["expected_rises"]
                or family["incomplete_groups"]
                or family["min_peak"]["volts"] < 1.62
                or family["max_reset"]["volts"] >= 0.18
            ):
                raise ValueError("incorrect pulse count, peak or reset")
        if (
            report["drivers"] != report["coverage"]["drivers"] * 9
            or len(report["handoffs"]) != 8
            or any(h["tx"]["before_first_rx"] != 64 for h in report["handoffs"])
        ):
            raise ValueError("incomplete handoffs")
    return out


def collect(work, *, repaired=False, early=False, tight=False):
    repaired = repaired or tight
    d = circuit(repaired=repaired, early=early, tight=tight)
    t, s = trace.read_raw(work / "trace.raw", d["source"]["stop_ps"])
    log = (work / "run.log").read_text().lower()
    if any(tag in log for tag in ("warning", "error", "abort")):
        raise ValueError(f"ngspice diagnostic in {work}")
    base = dot.measure(d, work)
    keep = (
        "annotation",
        "source",
        "data_offset_ps",
        "step_ps",
        "corner",
        "supply_v",
        "temperature_c",
        "ngspice",
        "deck_sha256",
        "includes_sha256",
        "samples",
        "samples_sha256",
        "energy_pj",
        "quality",
        "coverage",
        "common_q_bands_ps",
        "data_extrema",
        "handoffs",
    )
    report = {k: base[k] for k in keep}
    lines, _ = interface(d["source"]["words"], repaired, d["data_offset_ps"], tight)
    report.update(
        repaired=repaired,
        ramp_ps=80,
        boundary=area(d),
        tail=quiet_tail(d, t, s),
        drivers=base["half_supply"]["ordered_driver_pulses"],
        overlap=base["half_supply"]["tx"],
        interface_sha256=replay.digest("\n".join(lines).encode()),
    )
    # The standalone dot drives D near the external edge. Our buffered D transitions
    # can finish after half a period. Center the assignment window 200 ps later
    # while keeping every recorded TX edge and its measured setup and hold unchanged.
    origins = [r + 200 for r in replay.roots(d)]
    report["tx"] = check_tx(d, t, s, origins)
    report["tx"]["launch_10pct_delay_ps"] = [
        round(x + 200, 3) for x in report["tx"]["launch_10pct_delay_ps"]
    ]
    errors = {k: v for k, v in base["errors"].items() if k != "launch"}
    report["core_errors"] = dict(errors)
    if report["tx"]["failures"]:
        errors["tx"] = len(report["tx"]["failures"])
    if report["tail"]["quiet_ps"] <= 0:
        errors["tail"] = "no quiet time"
    report["input"] = launch_timing(d, t, s)
    report["launch"] = launch.qualify(report["input"])
    rd = readout(d)
    events = connected.observations(rd, t, s)
    payload = (json.dumps(events, separators=(",", ":"), allow_nan=False) + "\n").encode()
    report["events_sha256"] = replay.digest(payload)
    report["output"] = connected.read_bank(rd, events, bits=10)
    for key in ("launch", "output"):
        if not report[key]["passed"]:
            errors[key] = "timing"
    report.update(failures=errors, passed=not errors)
    (work / "pins.json").write_bytes(payload)
    (work / "results.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    verify(report, payload)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--simulate", action="store_true")
    parser.add_argument("--repaired", action="store_true")
    parser.add_argument(
        "--early",
        action="store_true",
        help="use the repaired drivers with an earlier external transition",
    )
    parser.add_argument(
        "--tight", action="store_true", help="use the generated cells and their routed wires"
    )
    args = parser.parse_args()
    if args.early:
        args.repaired = True
    if args.simulate:
        simulate(args.work, repaired=args.repaired, early=args.early, tight=args.tight)
    result = collect(args.work, repaired=args.repaired, early=args.early, tight=args.tight)
    print("launch", result["launch"]["slack_ps"])
    print("capture", result["output"]["margin_ps"])
    print("PASS" if result["passed"] else result["failures"])
    raise SystemExit(int(not result["passed"]))
