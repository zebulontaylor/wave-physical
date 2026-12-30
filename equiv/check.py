#!/usr/bin/env python3
"""Prove a SKY130 delay repair preserves each register input and top output."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

PREFIX = "sky130_fd_sc_hd__"
TT = PREFIX + "tt_025C_1v80.lib"


def prove(folder, top):
    # Expose register pins before flattening. This makes each Q an independent
    # shared input and keeps CLK and D observable even for a dead register.
    script = ["read_liberty -ignore_miss_func cells.lib", "design -save models"]
    for side in ("base", "edited"):
        script.append(f"""
design -load models
read_verilog -noautowire {side}.v
hierarchy -check -top {top}
check -assert
write_json {side}.json
expose -evert t:{PREFIX}dfxtp_*
flatten -noscopeinfo
select -assert-none t:$_DFF* t:$_DLATCH* t:$tribuf
check -assert
rename -top {side}
design -stash {side}
""")
    script.append("""
design -copy-from base base
design -copy-from edited edited
miter -equiv -flatten -make_outcmp base edited comparison
hierarchy -top comparison
opt
sat -verify -prove trigger 0 -show-ports -dump_json mismatch.json
""")
    (folder / "proof.ys").write_text("\n".join(script))
    run = subprocess.run(["yosys", "-q", "-e", ".*", "proof.ys"], cwd=folder, text=True,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if run.returncode:
        witness = folder / "mismatch.json"
        if witness.exists():
            signals = json.loads(witness.read_text())["signal"]
            failed = [s["name"][4:] for s in signals
                      if s["name"].startswith("cmp_") and s["wave"].startswith("0")]
            raise ValueError(f"SAT counterexample at {', '.join(failed)}")
        raise ValueError(run.stdout.strip() or f"yosys exited {run.returncode}")


def inventory(modules, top):
    mod = modules[top]
    ports = {name: (p["direction"], len(p["bits"]), p.get("offset", 0), p.get("upto", 0))
             for name, p in mod["ports"].items()}
    if any(bit in ("x", "z") for p in mod["ports"].values() for bit in p["bits"]):
        raise ValueError("undefined primary port bit")
    flops = set()
    for name, cell in mod["cells"].items():
        kind = cell["type"]
        if not kind.startswith(PREFIX):
            raise ValueError(f"unexpected cell {name} ({kind})")
        for pin, spec in modules[kind]["ports"].items():
            bits = cell["connections"].get(pin, [])
            if not bits and spec["direction"] == "output" and re.fullmatch(r"clkload\d+", name):
                continue
            if len(bits) != 1 or bits[0] in ("x", "z"):
                raise ValueError(f"missing or undefined {name}/{pin}")
        if kind.startswith(PREFIX + "dfxtp_"):
            # Only cut a Liberty model with direct, positive-edge CLK/D/Q.
            pins = modules[kind]["ports"]
            ff = [c for c in modules[kind]["cells"].values() if c["type"] == "$_DFF_P_"]
            if len(ff) != 1 or ff[0]["connections"] != {
                    "C": pins["CLK"]["bits"], "D": pins["D"]["bits"], "Q": pins["Q"]["bits"]}:
                raise ValueError(f"unsupported register model {kind}")
            flops.add(name)
    if not flops or not any(p[0] == "output" for p in ports.values()):
        raise ValueError("expected a registered design with outputs")
    return ports, flops


def graph(mod):
    """Name each net by its source pin so Verilog wire renaming is harmless."""
    drivers = {"0": "0", "1": "1"}
    loads = {}
    types = {}
    for name, port in mod["ports"].items():
        for i, bit in enumerate(port["bits"]):
            label = f"@{name}[{i}]"
            if port["direction"] == "input":
                drivers[bit] = label
            else:
                loads[label] = bit
    for name, cell in mod["cells"].items():
        types[name] = cell["type"]
        for pin, (bit,) in cell["connections"].items():
            label = f"{name}/{pin}"
            if cell["port_directions"][pin] == "output":
                drivers[bit] = label
            else:
                loads[label] = bit
    return types, {pin: drivers[bit] for pin, bit in loads.items()}


def compare(label, expected, actual):
    for key in sorted(expected.keys() | actual.keys()):
        if expected.get(key) != actual.get(key):
            raise ValueError(f"{label} at {key}: expected {expected.get(key)}, got {actual.get(key)}")


def remove_cts(edited, expected, original_sources, types, sources, launch_clock_stages):
    """Allow antenna diodes and clock trees without collapsing data buffers."""
    extras = types.keys() - expected.keys()
    clocks = {driver for pin, driver in original_sources.items() if pin.endswith("/CLK")}
    parents = {name + "/X": sources[name + "/A"] for name in extras
               if types[name].startswith(PREFIX + "clkbuf_")
               and "X" in edited["cells"][name]["connections"]}

    taps = {name for name in extras if name.startswith("wp_launch_delay_")}
    if launch_clock_stages is not None:
        stages = [f"wp_launch_delay_{i}" for i in range(launch_clock_stages)]
        if set(stages) != taps or any(types[name] != PREFIX + "clkbuf_1" for name in taps):
            raise ValueError("unexpected launch clock buffer inventory")

    def trace(driver):
        visited = set()
        chain = []
        while driver in parents:
            if driver in visited:
                raise ValueError(f"clock tree loop at {driver}")
            visited.add(driver)
            inst = driver.rsplit("/", 1)[0]
            if inst in taps:
                chain.append(inst)
            driver = parents[driver]
        return driver, chain[::-1]

    for name in extras:
        kind = types.pop(name)
        pins = edited["cells"][name]["connections"]
        if kind.startswith(PREFIX + "diode_"):
            del sources[name + "/DIODE"]
            continue
        dummy = re.fullmatch(r"clkload\d+", name) and pins.keys() == {"A"}
        if not (dummy or name + "/X" in parents) or trace(sources.pop(name + "/A"))[0] not in clocks:
            raise ValueError(f"unexpected routed addition {name} ({kind})")
    launches = 0
    for pin, driver in sources.items():
        if pin.endswith("/CLK"):
            sources[pin], chain = trace(driver)
            if launch_clock_stages is not None:
                inst = pin.rsplit("/", 1)[0]
                launch = original_sources[inst + "/D"].startswith("@")
                launches += launch
                if chain != (stages if launch else []):
                    raise ValueError(f"wrong launch clock stages at {pin}: {chain}")
    if launch_clock_stages and not launches:
        raise ValueError("no input registers for the launch clock chain")


def audit(edits, base, edited, routed, launch_clock_stages=None):
    # A transparent chain can move to the wrong branch without changing logic.
    types, sources = graph(base)
    data_sinks = {pin for pin, driver in sources.items()
                  if not pin.startswith("@") and not pin.endswith("/CLK")
                  and not driver.startswith("@") and driver not in ("0", "1")}
    previous = {}
    for i, edit in enumerate(edits):
        if "resize" in edit:
            inst = edit["instance"]
            if inst not in base["cells"] or "also" in edit or "sink" in edit:
                raise ValueError(f"invalid resize at {inst}")
            if types[inst].rsplit("_", 1)[0] != edit["resize"].rsplit("_", 1)[0]:
                raise ValueError(f"changed cell family at {inst}")
            types[inst] = edit["resize"]
            continue
        also = edit.get("also", [])
        if not isinstance(also, list) or type(edit["count"]) is not int or edit["count"] <= 0:
            raise ValueError(f"invalid delay edit {i}")
        sinks = frozenset([edit["sink"], *also])
        if len(sinks) != 1 + len(also) or not sinks <= data_sinks:
            raise ValueError(f"invalid or repeated data sink in edit {i}")
        # A later edit can extend a subset, leaving other loads on a tap.
        # Check the current drivers so distinct branches cannot silently rejoin.
        drivers = {sources[pin] for pin in sinks}
        if len(drivers) != 1:
            raise ValueError(f"edit {i} requires one shared driver")
        source, = drivers
        group = (sinks, edit["cell"])
        if any(previous.get(pin) == group for pin in sinks):
            raise ValueError(f"duplicate delay group in edit {i}")
        for j in range(edit["count"]):
            inst = f"wp_delay_{i}_{j}"
            if inst in types:
                raise ValueError(f"duplicate instance {inst}")
            types[inst] = edit["cell"]
            sources[inst + "/A"] = source
            source = inst + "/X"
        for pin in sinks:
            sources[pin] = source
            previous[pin] = group
    actual_types, actual_sources = graph(edited)
    if routed:
        remove_cts(edited, types, sources, actual_types, actual_sources, launch_clock_stages)
    compare("cell type", types, actual_types)
    compare("driver", sources, actual_sources)


def check(top, base, edited, liberty, plan=None, routed=False, launch_clock_stages=None):
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", top):
        raise ValueError("expected a simple top name")
    summary = {"top": top}
    if launch_clock_stages is not None:
        if not routed or type(launch_clock_stages) is not int or launch_clock_stages < 0:
            raise ValueError("launch clock stages require a routed check and a nonnegative count")
        summary["launch_clock_stages"] = launch_clock_stages
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        for label, path in (("base.v", base), ("edited.v", edited), ("cells.lib", liberty)):
            data = path.read_bytes()
            (folder / label).write_bytes(data)
            summary[label.split(".")[0] + "_sha256"] = sha256(data).hexdigest()
        prove(folder, top)
        original = json.loads((folder / "base.json").read_text())
        summary["yosys"] = original["creator"]
        before = original["modules"]
        after = json.loads((folder / "edited.json").read_text())["modules"]
        ports, flops = inventory(before, top)
        if (ports, flops) != inventory(after, top):
            raise ValueError("port layout or register identities changed")
        edits = []
        if plan:
            data = plan.read_bytes()
            spec = json.loads(data)
            if spec["top"] != top or spec["mapped_sha256"] != summary["base_sha256"]:
                raise ValueError("plan top or mapped_sha256 mismatch")
            edits = spec["edits"]
            summary["plan_sha256"] = sha256(data).hexdigest()
            summary["edits"] = len(edits)
        if plan or routed:
            audit(edits, before[top], after[top], routed, launch_clock_stages)
            summary["routed"] = routed
    summary.update(equivalent=True, registers=len(flops),
                   output_bits=sum(p[1] for p in ports.values() if p[0] == "output"))
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--top", required=True)
    parser.add_argument("--liberty", type=Path, help="defaults to TT in $SKY130HD")
    parser.add_argument("--plan", type=Path, help="also audit exact planned edits")
    parser.add_argument("--routed", action="store_true", help="audit data wiring after CTS")
    parser.add_argument("--launch-clock-stages", type=int, help="check each routed launch clock path")
    parser.add_argument("base", type=Path)
    parser.add_argument("edited", type=Path)
    args = parser.parse_args()
    if not args.liberty:
        if not os.getenv("SKY130HD"):
            parser.error("set SKY130HD or pass --liberty")
        args.liberty = Path(os.environ["SKY130HD"]) / TT
    try:
        print(json.dumps(check(**vars(args)), indent=2))
    except (ValueError, KeyError, OSError, TypeError) as exc:
        sys.exit(f"equivalence check failed: {exc}")


if __name__ == "__main__":
    main()
