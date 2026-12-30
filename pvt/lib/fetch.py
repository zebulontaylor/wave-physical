#!/usr/bin/env python3
"""Fetch and check the pinned single-supply SKY130 HD timing libraries."""

import argparse
from decimal import Decimal
from hashlib import sha256
from itertools import zip_longest
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

MANIFEST = Path(__file__).with_name("manifest.json")
OUT = MANIFEST.resolve().parents[2] / "build/pvt/lib"
PREFIX = "sky130_fd_sc_hd__"


def verified(path, expected):
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError(f"{path}: SHA-256 mismatch")
    return data


def inventory(data, name, row, manifest):
    """Check the operating point and return the ordered cell, pin and timing groups."""
    header = data[:data.index(b'    cell ("')].decode()
    attrs = dict(re.findall(r'^ +(\w+) : "?([^";]+)"?;', header, re.M))
    voltage, temp = row["voltage_v"], row["temperature_c"]
    rails = {float(v) for v in re.findall(r'voltage_map\("[^"]+", ([\d.]+)\)', header)}
    if (not header.startswith(f'library ("{PREFIX}{name}") {{\n')
            or attrs["default_operating_conditions"] != name
            or f'operating_conditions ("{name}") {{' not in header
            or float(attrs["voltage"]) != voltage or float(attrs["nom_voltage"]) != voltage
            or float(attrs["temperature"]) != temp or float(attrs["nom_temperature"]) != temp
            or rails != {0, voltage}):
        raise ValueError(f"{name}: inconsistent library or operating conditions")
    unit = re.search(r'capacitive_load_unit\(([\d.]+), "([a-z]+)"\);', header)
    if (float(attrs["revision"]) != manifest["revision"]
            or any(attrs[k] != manifest[k] for k in ("time_unit", "voltage_unit", "delay_model"))
            or not unit or f"{float(unit[1]):g}{unit[2]}" != manifest["capacitance_unit"].lower()
            or b"ccsn_first_stage (" in data or b"ccsn_last_stage (" in data):
        raise ValueError(f"{name}: unexpected units, revision, delay model or CCS noise data")
    cells, pins, arcs = b'cell ("', b'pin ("', b'timing () {'
    groups = [line for line in map(bytes.lstrip, data.splitlines())
              if line.startswith((cells, pins, arcs))]
    for token, key in ((cells, "cells"), (pins, "pins"), (arcs, "timing_groups")):
        if sum(line.startswith(token) for line in groups) != manifest[key]:
            raise ValueError(f"{name}: unexpected number of {key}")
    return groups


def timing_rows(data):
    """Keep the NLDM rows and their pin context in these specific Liberty files."""
    fields = ("cell (", "pin (", "function :", "direction :", "capacitance :",
              "rise_capacitance :", "fall_capacitance :", "max_transition :", "max_capacitance :")
    timing = noise = None
    for raw in data[data.index(b'    cell ("'):].splitlines():
        line = raw.lstrip()
        indent = len(raw) - len(line)
        if noise is not None:
            if indent == noise and line == b"}":
                noise = None
            continue
        # The frozen fast library includes noise models inside and outside timing groups.
        if line.startswith((b"ccsn_first_stage (", b"ccsn_last_stage (")):
            noise = indent
            continue
        text = line.decode()
        if text == "timing () {":
            timing = indent
        if timing is not None or text.startswith(fields):
            yield text
        if indent == timing and text == "}":
            timing = None


def normalize(line):
    if line.startswith("violation_delay_degrade_pct :"):
        line = line.replace('"', "")
    # The two serializers differ in trailing zeros and scientific notation.
    return re.sub(r'-?\d+\.\d+(?:[eE][+-]?\d+)?', lambda m: str(Decimal(m[0]).normalize()), line)


def compare(name, data, control):
    for a, b in zip_longest(timing_rows(data), timing_rows(control)):
        if a != b and (a is None or b is None or normalize(a) != normalize(b)):
            raise ValueError(f"{name}: different pin or timing row {a!r} vs {b!r}")


def provision(out, check=False, controls=None):
    manifest = json.loads(MANIFEST.read_bytes())
    url = f"https://raw.githubusercontent.com/{manifest['repository']}/{manifest['commit']}/timing"
    local = out / MANIFEST.name
    if check:
        if local.read_bytes() != MANIFEST.read_bytes():
            raise ValueError(f"{local}: manifest differs from {MANIFEST}")
    else:
        out.mkdir(parents=True, exist_ok=True)
    reference = None
    for name, row in manifest["corners"].items():
        path = out / row["file"]
        if not check and not path.exists():
            with TemporaryDirectory(dir=out) as tmp:
                staged = Path(tmp) / path.name
                subprocess.run(["curl", "-fsSL", "--retry", "3", "-o", str(staged),
                                f"{url}/{path.name}"], check=True)
                verified(staged, row["sha256"])
                staged.replace(path)
        data = verified(path, row["sha256"])
        groups = inventory(data, name, row, manifest)
        if reference is None:
            reference = groups
        elif groups != reference:
            raise ValueError(f"{name}: cell, pin or timing group inventory changed")
        if controls is not None and row["anchor"]:
            compare(name, data, verified(controls / path.name, row["control_sha256"]))
            print(f"{name}: pin data and timing groups match the frozen control")
    if not check:
        with TemporaryDirectory(dir=out) as tmp:
            staged = Path(tmp) / local.name
            staged.write_bytes(MANIFEST.read_bytes())
            staged.replace(local)
    print(f"Verified {len(manifest['corners'])} libraries in {out}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="check the local cache offline")
    parser.add_argument("--controls", type=Path, help="compare the three frozen OpenROAD libraries")
    args = parser.parse_args()
    try:
        provision(OUT, args.check, args.controls)
    except (OSError, ValueError, subprocess.CalledProcessError) as e:
        parser.exit(1, f"{e}\n")
