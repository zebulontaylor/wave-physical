"""Launch a held 64-bit tile operand from transparent-low HD latches."""

from hashlib import sha256
import json
import re
from pathlib import Path
import sys
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact.design import BUILD, HERE, circuit
from surfing.reference import hd
from surfing.tile import run
from surfing.reference.measure import band
from surfing.sync.check import slews
from surfing.tile.measure import check_pair, span
from surfing.tile.trace import edges, events, read_raw, widths

LATCH = "sky130_fd_sc_hd__dlxtn_1.spice"
DIGEST = "c65c88c89774bd7c8f5c0f53474c73d3fab34a281c0049ab8569a4113fbaeb04"


def latch():
    """Use the same 360 nm pass device and diffusion proxy as the HD DFF bench."""
    path = BUILD / LATCH
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(urlopen(f"{hd.HD}/cells/dlxtn/{LATCH}", timeout=30).read())
    if sha256(path.read_bytes()).hexdigest() != DIGEST:
        raise ValueError("different SKY130 latch model")
    header, body = path.read_text().split(".subckt ")
    lines = body.splitlines()
    if lines[0] != "sky130_fd_sc_hd__dlxtn_1 D GATE_N VGND VNB VPB VPWR Q":
        raise ValueError("different latch pin order")
    out = [header, ".subckt dlxtn_1 D GATE_N VGND VNB VPB VPWR Q"]
    for row in lines[1:-1]:
        x, d, g, s, b, name, w, l = row.split()
        width = float(w[2:-1])/1e6
        if name == hd.PR + "special_nfet_01v8" and width == .36:
            name = hd.PR + "nfet_01v8"
        if l != "l=150000u" or name not in (hd.PR+"nfet_01v8", hd.PR+"pfet_01v8_hvt"):
            raise ValueError("unknown latch device")
        a, p = .29*width, 2*(.29+width)
        out.append(f"M{x[1:]} {d} {g} {s} {b} {name}__model w={width} l=0.15"
                   f" ad={a:g} as={a:g} pd={p:g} ps={p:g} nrd=0 nrs=0 sa=0 sb=0 sd=0 nf=1")
    return "\n".join(out+[".ends", ""])


def drive_word(words, bit, roots, offset, ramp, vdd):
    level = ((words[0] >> bit) & 1)*vdd
    values = [f"0 {level}"]
    for t, word in zip(roots[1:], words[1:], strict=True):
        new = ((word >> bit) & 1)*vdd
        if new != level:
            values.append(f"{t+offset-ramp/2:g}p {level} {t+offset+ramp/2:g}p {new}")
            level = new
    return f"Vext{bit} ext{bit} 0 PWL({' '.join(values)})"


def interface(d, group=8, *, offset=-150, ramp=80, clk_ps=80, wire=6, spine=8, high=None):
    """Buffer the four spine roots and give each group of latches its own local clock."""
    if d["corner"] != "tt" or group not in (4, 8) or len(d["groups"]) != 64:
        raise ValueError("TT tile launch groups have four or eight latches")
    source = d["source"]
    vdd, words, period = d["supply_v"], source["words"], source["period_ps"]
    high = period//2 if high is None else high
    roots = [source["rise_ps"]+j*period for j in range(len(words))]
    text = d["deck"]
    clock = run.sweep.source("clk", "clk 0", roots, period/2, [vdd]*len(words))
    lines = ["Vclk clk 0 PWL(0 0"]
    for r in roots:
        a, b = r-clk_ps//2, r+clk_ps//2
        lines.append(f"+ {a}p 0 {b}p {vdd} {a+high}p {vdd} {b+high}p 0")
    if text.count(clock) != 1:
        raise ValueError("missing clock source")
    text = text.replace(clock, "\n".join(lines)+")\n")
    net = ['.include "hd.spice"', '.include "latch.spice"']
    controls, static = [], []
    for k in range(4):
        for line in (f"Xb{k}_neg0", f"Xb{k}_0"):
            if text.count(f"{line} clk ") != 1:
                raise ValueError("wrong spine feed")
            text = text.replace(f"{line} clk ", f"{line} sp{k} ")
        controls.append(f"sp{k}")
    controls.extend(f"lc{k}" for k in range(64//group))
    for pin in controls:
        cap = spine if pin.startswith("sp") else wire
        net.extend([f"X{pin} clk 0 0 vdd vdd {pin} clkbuf_4", f"C{pin} {pin} 0 {cap:g}f",
                    f".save v({pin})"])
    for i in range(64):
        net.extend([drive_word(words, i, roots, offset, ramp, vdd),
                    f"Xl{i} ext{i} lc{i//group} 0 0 vdd vdd d{i} dlxtn_1",
                    f"Cl{i} d{i} 0 1f", f".save v(ext{i}) v(d{i})"])
        static.extend((f"ext{i}", f"d{i}"))
    held = "\n".join(run.stimuli(range(64), words, roots, period, vdd)[2:])
    if text.count(held) != 1:
        raise ValueError("unexpected original data phase")
    text = text.replace(held, "\n".join(net))
    return dict(d, deck=text, static=static, clocks=controls, group=group,
                frontend=dict(ext_ps=offset, ramp_ps=ramp, clk_ps=clk_ps, group=group,
                              gate_wire_ff=wire, spine_wire_ff=spine, high_ps=high))


def pilot(d):
    """Exercise a quarter tile of transmitters, with the same clock and pulse fanout."""
    keep = []
    for line in d["deck"].splitlines():
        if line.startswith("Xg"):
            break
        if re.match(r"(?:Xb|Cb|Xp|Rp|Cwirep|Cpadp)[1-3]_", line):
            continue
        pin = re.match(r"(?:[XC]l|Xtx|Vext|\.save v\(ext)(\d+)", line)
        if pin and int(pin[1]) >= 16:
            continue
        clock = re.match(r"(?:[XC]|\.save v\()(lc|sp)(\d+)", line)
        if clock and int(clock[2]) >= (1 if clock[1] == "sp" else 16//d["group"]):
            continue
        keep.append(line)
    for i in range(64):
        for pin in run.rail(i):
            keep.append(f"C{pin} {pin} 0 8f")
        keep.append(f".save v(t{i}) v(n{i})")
    keep.append(".save v(clk)")
    for j, row in enumerate(d["pins"]["leaves"]):
        for pin in row[:len(row)//4]:
            if j:
                keep.append(f"C{pin} {pin} 0 3f")
            else:
                keep.append(f".save v({pin})")
    stop = d["source"]["stop_ps"]
    keep.extend([".control", "set num_threads=1", f"tran 2p {stop}p 0 2p",
                 "write trace.raw all", "quit", ".endc", ".end", ""])
    return dict(d, deck="\n".join(keep), pilot=True)


def simulate(d, dest, cells=None):
    dest.mkdir(parents=True, exist_ok=False)
    run.stage_deck(d, dest)
    ports = hd.stage(dest, "tt")
    if ports["clkbuf_4"] != "A VGND VNB VPB VPWR X".split():
        raise ValueError("different clock buffer")
    (dest / "latch.spice").write_text(latch())
    for key, text in (cells or {}).items():
        (dest / key).write_text(text)
    run.simulate(dest)


def observations(d, dest):
    """Check every changing input, launch pulse and latch opening in the raw trace."""
    time, signals = read_raw(dest / "trace.raw", d["source"]["stop_ps"])
    voltage = d["supply_v"]
    n = 16 if d.get("pilot") else 64
    words = d["source"]["words"]
    p = d["source"]["period_ps"]
    clocks = [f"lc{i}" for i in range(n//d["group"])]
    low, delay, rise, fall = [], [], [], []
    root = edges(time, signals["clk"], voltage/2)
    roots = root["rise_ps"]
    if (roots != [d["source"]["rise_ps"] + j*p for j in range(len(words))] or
            widths(root) != [d["frontend"]["high_ps"]]*len(words)):
        raise ValueError("wrong external clock")
    gates = {}
    for clock in clocks:
        mark = edges(time, signals[clock], voltage/2)
        gates[clock] = mark["rise_ps"]
        slopes = slews(time, signals[clock], voltage)
        rise.extend(slopes[:len(words)])
        fall.extend(slopes[len(words):])
        delay.extend(a-b for a,b in zip(mark["rise_ps"], roots, strict=True))
        low.extend(a-b for a,b in zip(mark["rise_ps"][1:], mark["fall_ps"][:-1], strict=True))
        if (len(slopes) != 2*len(words) or min(mark["peak_v"]) < .9*voltage or
                min(widths(mark)) <= 0):
            raise ValueError(f"invalid clock at {clock}")
    external, pre, post, lead, trail, peaks = [], [], [], [], [], []
    for i in range(n):
        values = [(word >> i) & 1 for word in words]
        changes = sum(a != b for a,b in zip(values, values[1:]))
        if (len(slews(time, signals[f"d{i}"], voltage)) != changes or
                any(sum(len(edges(time, signals[f"d{i}"], voltage*level)[k])
                        for k in ("rise_ps","fall_ps")) != changes for level in (.1,.9))):
            raise ValueError(f"wrong latch transition count at {i}")
        external.extend(slews(time, signals[f"ext{i}"], voltage))
        gate = gates[f"lc{i//d['group']}"]
        fast = edges(time, signals[f"f{4*i}"], voltage*.1)
        for j, (want, close, on, off) in enumerate(zip(values, gate, fast["rise_ps"],
                                                        fast["fall_ps"], strict=True)):
            ext, lo, hi = band(time, signals[f"ext{i}"], close, voltage)
            held, left, right = band(time, signals[f"d{i}"], (on+off)/2, voltage)
            if ext != want or held != ext:
                raise ValueError(f"wrong launch on bit {i}, word {j}")
            pre.append(close-lo)
            post.append(hi-close)
            lead.append(on-left)
            trail.append(right-off)
        for k in range(4*i,4*i+4):
            pair = run.rail(k)
            traces = {pin:edges(time, signals[pin], voltage/2) for pin in pair}
            pulses = events(pair, traces)
            if [v for _,_,v in pulses] != values:
                raise ValueError(f"incorrect TX sequence at {k}")
            check_pair(pair, pulses, signals, time, voltage)
            peaks.extend(v for pin in pair for v in traces[pin]["peak_v"])
    if min(peaks) < .9*voltage:
        raise ValueError("runt at transmitter output")
    insertion = []
    for k in range(n//16):
        marks = edges(time, signals[f"sp{k}"], voltage/2)
        insertion.extend(a-b for a,b in zip(marks["rise_ps"], roots, strict=True))
    return dict(low=span(low), delay=span(delay), slew=span(rise+fall), rise_slew=span(rise),
                fall_slew=span(fall), data_slew=span(external), ext_pre=span(pre),
                ext_post=span(post), tx_pre=span(lead), tx_post=span(trail), spine=span(insertion),
                pulses=len(peaks), min_peak_v=min(peaks))


def qualify(data):
    """Apply TT480 directional slew, latch pulse width and transmitter budgets."""
    limits = json.loads((HERE / "constraints.json").read_bytes())
    for field, bound in (("rise_slew", "max_rise_ps"), ("data_slew", "max_data_ps")):
        if data[field][0] < limits["min_slew_ps"] or data[field][1] > limits[bound]:
            raise ValueError(f"outside Liberty range at {field}")
    if data["fall_slew"][0] < limits["min_slew_ps"]:
        raise ValueError("outside Liberty range at latch opening")
    maximum = min(int(k) for k in limits["min_low"] if int(k) >= data["fall_slew"][1])
    # The sync benches allow 20 ps uncertainty and 6 ps duration error at TT480.
    need = dict(low=limits["min_low"][str(maximum)]+26,
                ext_pre=limits["setup_rising"]+26, ext_post=limits["hold_rising"]+26,
                tx_pre=20, tx_post=26)
    slack = {key:round(data[key][0]-requirement, 3) for key,requirement in need.items()}
    return dict(budget_ps=need, slack_ps=slack, passed=min(slack.values()) >= 0)
