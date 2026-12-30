"""Connect the routed controller directly to the monitor on a shared reference."""

from hashlib import sha256
import re

from pvt.gate.assemble import digest, pins, read, require, trial
from pvt.lib import fetch

SEPARATOR = "\n`timescale 1ps/1fs\n"


def sensor_paths(sdf, samples):
    """Sum the MAXIMUM SDF arcs to each tap relative to its capture clock, in fs."""
    if "(TIMESCALE 1ns)" not in sdf:
        raise ValueError("expected the 1 ns OpenSTA SDF timescale")
    arcs = {}
    delays = r" \([0-9.]+:[0-9.]+:(\d+\.\d{6})\)" * 2

    def add(src, dst, rise, fall, pin=""):
        if dst in arcs:
            raise ValueError(f"multiple sensor drivers at {dst}")
        arcs[dst] = src, [int(v.replace(".", "")) for v in (rise, fall)], pin

    for src, dst, rise, fall in re.findall(r"\(INTERCONNECT (\S+) (\S+)" + delays, sdf):
        add(src, dst, rise, fall)
    pattern = (r"\(INSTANCE (\w+)\)\s+\(DELAY\s+\(ABSOLUTE\s+"
               r"\(IOPATH (A|\(posedge CLK\)) ([XYQ])" + delays)
    for cell, port, pin, rise, fall in re.findall(pattern, sdf):
        src = "CLK" if port == "(posedge CLK)" else port
        add(f"{cell}/{src}", f"{cell}/{pin}", rise, fall, pin)

    def path(dest, edge):
        total, visited = 0, set()
        while dest != "clk":
            if dest in visited or dest not in arcs:
                raise ValueError(f"missing or cyclic sensor path at {dest}")
            visited.add(dest)
            dest, values, pin = arcs[dest]
            total += values[edge]
            # On these chains Y is inverting. Launch Q always uses the rising clock.
            if pin == "Y":
                edge ^= 1
            elif pin == "Q":
                edge = 0
        return total, len(visited)

    result = {}
    for cell in samples:
        clock, n = path(f"{cell}/CLK", 0)
        for edge, name in enumerate(("rise", "fall")):
            arrival, m = path(f"{cell}/D", edge)
            result[f"{cell}/D:{name}"] = arrival - clock, m + n
    return result


def verify_rtl(info, rtl):
    if info["top"] != "pvt_control_wave":
        raise ValueError("unexpected routed controller top")
    source = info["source_sha256"]
    for name, text in rtl.items():
        if sha256(text.encode()).hexdigest() != source[name]:
            raise ValueError(f"routed controller used a different {name}")


def metadata(folder, cases, rtl):
    info = read(folder / "manifest.json")
    verify_rtl(info, rtl)
    for name in ("routed.v", "cells.v"):
        require(folder / name, info["sha256"][name])
    libraries = read(fetch.MANIFEST)["corners"]
    for tag in cases:
        require(folder / f"{tag}.sdf", info["annotation"][tag]["sdf_sha256"])
        lib = libraries[tag]
        if info["source_sha256"][lib["file"]] != lib["sha256"]:
            raise ValueError(f"{tag} controller uses a different library")
    banks = []
    cells = trial.inventory((folder / "routed.v").read_text())
    for i in range(4):
        name, = [n for n, (kind, ports) in cells.items()
                 if "__dfxtp_" in kind and ports["D"] == f"taps[{i}]"]
        if name != info["tap_registers"][f"taps[{i}]"]:
            raise ValueError("controller sample registers differ from the gate export")
        banks.append(name)
    return dict(samples=banks, netlist_sha256=digest(folder / "routed.v"),
                annotation={tag: info["annotation"][tag] for tag in cases})


def verify_source(staged, rtl, info):
    if "control" not in info:
        return staged == rtl
    if not staged.startswith(rtl + SEPARATOR):
        return False
    netlist = staged[len(rtl + SEPARATOR):]
    return sha256(netlist.encode()).hexdigest() == info["control"]["netlist_sha256"]


def direct(source, samples):
    """The routed probe flop replaces the RTL bench's half-period drive adapter."""
    start = source.index("    // Move the RTL driver")
    stop = source.index("    initial begin", start)
    observers = []
    for bit, cell in enumerate(samples):
        observers.append(f'    always @(posedge control.{cell}.CLK) '
                         f'$fdisplay(cal_log, "S %0d {bit} %b", now_fs(), control.{cell}.D);')
    source = source[:start] + "\n".join(observers) + "\n\n" + source[stop:]
    return (source.replace(", sensor_input, pass_clock", ", pass_clock")
            .replace("    int cal_log", "    wire sensor_input = probe;\n    int cal_log")
            .replace("wave_clock_pvt control", "pvt_control_wave control"))


def annotate(annotations, name, cases):
    for tag in cases:
        path = f"../gate/{name}/"
        sensor = f'        $sdf_annotate("{path}sensor_{tag}.sdf", sensor, , , "MAXIMUM");'
        control = f'        $sdf_annotate("{path}control_{tag}.sdf", control, , , "MAXIMUM");'
        if annotations.count(sensor) != 1:
            raise ValueError("missing sensor SDF")
        annotations = annotations.replace(sensor, sensor + "\n" + control)
    return annotations


def check_samples(trace, trial_dir, tag, control):
    sdf = trial_dir / f"control_{tag}.sdf"
    require(sdf, control["annotation"][tag]["sdf_sha256"])
    # The shared clock walker uses the name of the tile's primary clock.
    text = sdf.read_text().replace("(INTERCONNECT ref_clk ", "(INTERCONNECT clk ")
    insertions = pins.clock_insertions(text, control["samples"])
    ref = trace["R"]
    for bit, cell in enumerate(control["samples"]):
        samples = [(t, value) for t, b, value in trace["S"] if b == str(bit)]
        if len(samples) not in (len(ref), len(ref)-1):
            raise ValueError(f"missing sample clocks at {cell}")
        for i, (t, value) in enumerate(samples):
            if t != ref[i][0] + insertions[cell] or (i >= 17 and value != ref[i][2][3-bit]):
                raise ValueError(f"controller {cell} sampled a different tap at {t} fs")
    return insertions
