"""Measure supply components of the routed registered dot at fixed 1.8 V."""

import argparse
from collections import Counter
import os
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.readout import registered
from surfing.reference import hd
from surfing.tile import trace

DYNAMIC = {"sand", "smaj", "sxor", "sxor3", "sbuf"}
SOURCE = HERE.parents[1] / "build/surfing/readout/regdot1"


def role(row):
    _, drain, gate, source, bulk, model = row[:6]
    if "vdd" not in (drain, source):
        return None
    load = source if drain == "vdd" else drain
    if gate == "fast":
        if "nfet" in model and load in ("yt", "yf"):
            return "assist"
        if "pfet" in model and load in ("gt", "gf"):
            return "precharge"
    if "pfet" in model and gate in ("gt", "gf"):
        return "output" if load in ("yt", "yf") else "keeper"
    raise ValueError(f"unexpected dynamic cell device {row}")


def split(text):
    """Split only D/S current. Bulk and capacitor currents retain the original pin."""
    rails, lines = {}, []
    for line in text.splitlines():
        if line.startswith(".subckt "):
            kind = line.split()[1]
            ports = rails[kind] = []
            header = len(lines)
        if line.startswith("M"):
            fields = line.split()
            part = role(fields)
            if part:
                if part not in ports:
                    ports.append(part)
                for j in (1, 3):
                    if fields[j] == "vdd":
                        fields[j] = "rail_" + part
                line = " ".join(fields)
        if line == ".ends":
            lines[header] += "".join(" rail_" + part for part in ports)
        lines.append(line)
    if set(rails) != DYNAMIC:
        raise ValueError("unexpected gate library")
    return "\n".join(lines) + "\n", rails


def family(name, kind):
    if kind in DYNAMIC or kind.startswith("surf_"):
        return kind
    if name.startswith("Xb") and kind.startswith("inv_"):
        return "spine"
    if name.startswith("Xp"):
        return "leaf" if "_l" in name else "branch"
    if name.startswith(("Xlc", "Xcap", "Xsp", "Xk")):
        return "clock"
    if name.startswith("Xout"):
        return "capture"
    if name.startswith(("Xl", "Xdb", "Xinv", "Xboost")):
        return "launch"
    raise ValueError(f"unrecognized part {name}")


def instrument(deck, rails, *, independent=False):
    """A positive probe current delivers power. Series probes retain the shared source."""
    loads, sensors = Counter(), set()
    lines = []

    def node(label):
        sensors.add(label)
        return "rail_" + label

    for line in deck.splitlines():
        if line.startswith("X"):
            name, *pins, kind = line.split()
            group = family(name, kind)
            loads[group] += 1
            if "vdd" not in pins:
                raise ValueError(f"missing VDD on {name}")
            base = group + "_bias" if kind in rails else group
            pins = [node(base) if p == "vdd" else p for p in pins]
            pins.extend(node(f"{group}_{part}") for part in rails.get(kind, []))
            line = " ".join([name, *pins, kind])
        elif line == ".save i(vdd)":
            for key in sorted(sensors):
                ports = f"0 rail_{key} -1.8" if independent else f"vdd rail_{key} 0"
                lines.extend([f"Vmon_{key} {ports}", f".save i(vmon_{key})"])
        elif " vdd " in line and not line.startswith("Vdd "):
            raise ValueError(f"unsensed VDD terminal {line}")
        lines.append(line)
    return "\n".join(lines) + "\n", dict(loads), sorted(sensors)


def model(src):
    row = registered.verify("registered-dot")
    if (hd.digest(src/"run.sp") != row["deck_sha256"]
            or trace.payload_sha256(src/"trace.raw") != row["samples_sha256"]):
        raise ValueError("expected the saved TT640 dot")
    for name, digest in row["includes_sha256"].items():
        if hd.digest(src/name) != digest:
            raise ValueError(f"changed {name}")
    parts, rails = split((src/"tight.spice").read_text())
    deck, loads, sensors = instrument((src/"run.sp").read_text(), rails, independent=True)
    return row, deck, parts, loads, sensors


def stage(src, work):
    row, deck, parts, loads, sensors = model(src)
    work.mkdir(exist_ok=False)
    for name in row["includes_sha256"]:
        shutil.copyfile(src/name, work/name)
    (work/"tight.spice").write_text(parts)
    (work/"run.sp").write_text(deck)
    print(loads, sensors, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--src", type=Path, default=SOURCE)
    parser.add_argument("--simulate", action="store_true")
    args = parser.parse_args()
    stage(args.src, args.work)
    if args.simulate:
        with (args.work/"run.log").open("w") as log:
            subprocess.run(["ngspice", "-n", "-b", "-r", "parts.raw", "run.sp"], cwd=args.work,
                           env={**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"},
                           stdout=log, stderr=subprocess.STDOUT, check=True)
