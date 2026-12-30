"""Compare the SXOR pulse with and without resistance in the same extracted network."""

from collections import defaultdict
import json
from math import isfinite
import os
from pathlib import Path
import re
import subprocess
import sys

from build import BUILD, digest, invoke
from cells import surfing
from compare import HERE, extracted

WORK = BUILD/"resistance"
TRIALS = ("01", "01", "01", "11", "11", "11")
PORTS = "vss vdd af bt bf at fast yt yf"


def script():
    # Place ports at the labelled pad centres so extresist has a physical
    # reference for an external source. Keep both supplies ideal.
    out = []
    index = 0
    for line in surfing("sxor").script().splitlines():
        if line == "extract all":
            out.extend(("extresist ignore vdd", "extresist ignore vss",
                        "extresist mindelay 0", "extresist threshold 0",
                        "extract do resistance"))
        if line == "ext2spice cthresh 0":
            out.append("ext2spice extresist on")
        out.append(line)
        if line.startswith("label "):
            index += 1
            out.append(f"port make {index}")
    return "\n".join(out)+"\n"


def contract(text):
    """Replace resistors by shorts, preserving every capacitor and junction."""
    adj = defaultdict(set)
    count = 0
    for line in text.splitlines():
        if line.startswith("R"):
            _, a, b, resistance = line.split()
            if a == b or not (0 < float(resistance) < float("inf")):
                raise ValueError(line)
            adj[a].add(b)
            adj[b].add(a)
            count += 1
    ports = set(PORTS.split())
    aliases = {}
    for seed in adj:
        if seed in aliases:
            continue
        todo, group = {seed}, set()
        while todo:
            node = todo.pop()
            group.add(node)
            todo.update(adj[node]-group)
        external = group & ports
        if len(external) > 1 or external & {"vss", "vdd"}:
            raise ValueError(f"Unexpected port connection {external}")
        name = min(external or group)
        aliases.update({n: name for n in group})
    if f".subckt sxor {PORTS}" not in text:
        raise ValueError("Changed port order")
    nets = set(aliases.values())
    lines = []
    for line in text.splitlines():
        if line.startswith("R"):
            continue
        if line.startswith(("C", "X")):
            fields = line.split()
            for i in range(1, 5 if line.startswith("X") else 3):
                fields[i] = aliases.get(fields[i], fields[i])
                if fields[i] not in nets | {"vss", "vdd"}:
                    raise ValueError(f"Unextracted terminal in {line}")
            line = " ".join(fields)
        lines.append(line)
    shorted = "\n".join(lines)+"\n"
    # Check the original transistors and all terminals after contraction.
    _, devices, _ = extracted("sxor", shorted)
    return shorted, {"resistors": count, "signal_nets": len(nets), "drawn_fets": devices}


def deck(file, pins):
    lines = ["SXOR resistance sensitivity", ".option scale=1u", ".temp 25",
             ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
             '.include "../../models/lod.spice"']
    for kind in "np":
        for card in ("tt", "mismatch"):
            lines.append(f'.include "../../models/sky130_fd_pr__{kind}fet_01v8__{card}.corner.spice"')
    lines.extend([f'.include "{file}"', "Vdd vdd 0 1.8"])
    for pin in ("at", "af", "bt", "bf", "fast"):
        edges = []
        for i, bits in enumerate(TRIALS):
            t = 500 + i*1500
            if pin == "fast":
                if i % 3 != 2:
                    continue
                t += 30
                width = 244
            else:
                if (pin[1] == "t") != (bits[int(pin[0] == "b")] == "1"):
                    continue
                width = 180
            end = t+width
            edges.append(f"{t-40}p 0 {t+40}p 1.8 {end-40}p 1.8 {end+40}p 0")
        voltage = "PWL(0 0 " + " ".join(edges) + ")" if edges else "0"
        lines.append(f"V{pin} {pin} 0 {voltage}")
    lines.extend([f"Xcell {pins} sxor", "Ct yt 0 6f", "Cf yf 0 6f", ".tran 2p 9n 0 2p"])
    for i in (1, 2, 4, 5):
        t = 500+i*1500
        active, idle = ("yt", "yf") if i < 3 else ("yf", "yt")
        lines.extend((f".meas tran t{i} WHEN v({active})=.9 RISE=1 TD={t}p",
                      f".meas tran hi{i} MAX v({active}) FROM={t}p TO={t+900}p",
                      f".meas tran lo{i} MAX v({idle}) FROM={t}p TO={t+900}p"))
    lines.extend((".control", "set num_threads=1", "run", "quit", ".endc", ".end"))
    return "\n".join(lines)+"\n"


def measure(name, file, pins):
    (WORK/f"{name}.sp").write_text(deck(file, pins))
    subprocess.run(["ngspice", "-n", "-b", name+".sp", "-o", name+".log"], cwd=WORK,
                   check=True, stdout=subprocess.DEVNULL,
                   env={**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"})
    log = (WORK/f"{name}.log").read_text()
    if re.search(r"warning|abort|error|failed", log, re.I):
        raise ValueError(f"Check {name}.log")
    samples = {k: float(v) for k, v in re.findall(r"^((?:t|hi|lo)\d)\s*=\s*(\S+)", log, re.M)}
    values = {}
    for i in (1, 2, 4, 5):
        delay = samples[f"t{i}"]*1e12 - (500+i*1500)
        peak, low = samples[f"hi{i}"], samples[f"lo{i}"]
        if not (0 < delay < 900 and isfinite(peak) and peak > 1.62 and isfinite(low) and low < .9):
            raise ValueError(f"Unexpected pulse in {name} slot {i}")
        key = TRIALS[i] + ("_assisted" if i % 3 == 2 else "_off")
        values[key] = {"delay_ps": round(delay, 2), "active_peak_v": peak, "idle_peak_v": low}
    return values


def main():
    sys.path.insert(0, str(HERE.parent))
    import sweep
    sweep.fetch_models()
    WORK.mkdir(parents=True, exist_ok=True)
    raw = invoke("sxor", script(), WORK)
    shorted, result = contract(raw)
    (WORK/"shorted.spice").write_text(shorted)
    pins = PORTS.replace("vss", "0")
    result["shorted"] = measure("shorted", "shorted.spice", pins)
    result["distributed"] = measure("rc", "sxor.spice", pins)
    result["lumped"] = measure("c", "../../../../surfing/layout/rails.spice",
                               "at af bt bf fast yt yf vdd")
    result["sha256"] = {p.name: digest(p) for p in (
        Path(__file__), WORK/"sxor.spice", HERE/"rails.spice", HERE.parent/"models.sha256")}
    result["ngspice"] = re.search(r"ngspice-[\d.]+", (WORK/"rc.log").read_text())[0]
    (WORK/"resistance.json").write_text(json.dumps(result, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
