"""Rewire the clock buffers of a routed two-bank single-rail dot."""

import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
import shutil

from . import map as mapper, route
from .evidence import inventory
from ..wires.report import digest


def _groups(design):
    """Identify clock buffers by their source, retaining data-path buffers."""
    roots = {port: (stage, pin) for pin, ports in
             (("FAST", design["phases"]), ("E", design["evaluates"]))
             for stage, port in enumerate(ports)}
    if len(roots) != 4 or len(design["banks"]) != 2:
        raise ValueError("expected separate FAST and E roots for two banks")
    cells = design["cells"]
    loads = defaultdict(list)
    for cell in cells:
        output = mapper.output_pin(cell["type"])
        for pin, net in cell["pins"].items():
            if pin != output:
                loads[net].append((cell, pin))
    clocks = set()
    leaves = set()
    for root, (stage, control) in roots.items():
        pending = [root]
        while pending:
            net = pending.pop()
            if not loads[net]:
                raise ValueError(f"unconnected clock net {net}")
            for cell, pin in loads[net]:
                if cell["stage"] != stage:
                    raise ValueError(f"cross-bank clock {net}")
                if cell["type"] == mapper.RELAY and pin == control:
                    leaves.add((cell["name"], pin))
                    continue
                if cell["type"] != mapper.BUFFER or pin != "A" or cell["name"] in clocks:
                    raise ValueError(f"invalid clock load on {net}")
                clocks.add(cell["name"])
                pending.append(cell["pins"]["X"])
    data = [cell for cell in cells if cell["name"] not in clocks]
    expected = {(cell["name"], pin) for cell in data if cell["type"] == mapper.RELAY
                for pin in ("FAST", "E")}
    if leaves != expected:
        raise ValueError("missing clock connection")
    relays = [{int(cell["name"].removeprefix(f"l{stage}_")): cell for cell in data
               if cell["type"] == mapper.RELAY and cell["stage"] == stage}
              for stage in range(2)]
    return data, relays


def regroup(design, *, early_e, fast_a, late1=(), parallel_e=()):
    """Split FAST in parallel and delay selected E leaves by one buffer.

    Relay numbers are the suffixes in l0_N and l1_N. The first bank's
    early_e group uses the first E buffer directly. Its other relays use
    the second buffer. The output bank uses a second E buffer for late1.
    With parallel_e, three separate buffers drive the first bank's E pins
    directly from eval0. The third group takes the remaining relays.
    """
    data, relays = _groups(design)
    for name, group, bank in (("early_e", early_e, 0), ("fast_a", fast_a, 0), ("late1", late1, 1)):
        if ((not group and bank == 0) or len(set(group)) != len(group)
                or not set(group) < relays[bank].keys()):
            raise ValueError(f"invalid {name} relay group")
    if parallel_e and (len(set(parallel_e)) != len(parallel_e)
                       or set(parallel_e) & set(early_e)
                       or not (set(early_e) | set(parallel_e)) < relays[0].keys()):
        raise ValueError("invalid parallel_e relay group")

    clocks = []

    def buffer(name, bank, source, leaf):
        clocks.append(dict(name=name, stage=bank, type=mapper.BUFFER, pins=dict(A=source, X=leaf)))
        return leaf

    for bank in range(2):
        e = buffer(f"eclk{bank}", bank, design["evaluates"][bank], f"eroot{bank}")
        fast = buffer(f"clk{bank}", bank, design["phases"][bank], f"root{bank}")
        if bank == 0:
            source = design["evaluates"][0]
            later = buffer("ebuf0_1", 0, source if parallel_e else e, "eleaf0_1")
            middle = buffer("ebuf0_2", 0, source, "eleaf0_2") if parallel_e else later
            other = buffer("buf0_1", 0, design["phases"][0], "leaf0_1")
            for number, cell in relays[0].items():
                enable = middle if number in parallel_e else later
                cell["pins"].update(E=e if number in early_e else enable,
                                    FAST=fast if number in fast_a else other)
        else:
            later = buffer("ebuf1_1", 1, e, "eleaf1_1") if late1 else e
            for number, cell in relays[1].items():
                cell["pins"].update(E=later if number in late1 else e, FAST=fast)
    design["cells"] = clocks + data


def remap(source, out, liberty, *, early_e, fast_a, late1=(), parallel_e=()):
    """Verify the routed source, change the pulse trees and prove the new mapping."""
    summary, _ = inventory(source)
    design = json.loads((source / "design.json").read_text())
    report = json.loads((source / "balance.json").read_text())
    if ("evaluates" not in design or liberty.name != mapper.TT
            or digest(liberty) != design["sha256"][mapper.TT]
            or digest(mapper.RTL) != design["sha256"][mapper.RTL.name]):
        raise ValueError("expected a pulse mapping with its original library and RTL")

    regroup(design, early_e=early_e, fast_a=fast_a, late1=late1, parallel_e=parallel_e)
    out.mkdir(parents=True)
    for filename in ("source.v", "small.lib"):
        shutil.copyfile(source / filename, out / filename)
    mapper.emit(out, design)
    mapper.prove(out, design, liberty)
    design["sha256"]["mapped.v"] = digest(out / "mapped.v")
    # The D cones and their ideal-wire timing stay the same. The new E
    # and FAST paths need fresh extraction before scheduling the pulses.
    report.pop("feedback", None)
    report.update(source_sha256=summary["sha256"]["mapped.v"], mapped_sha256=design["sha256"]["mapped.v"],
                  clock_rewire=dict(early_e=early_e, fast_a=fast_a, late1=late1, fast_topology="split"))
    if parallel_e:
        report["clock_rewire"]["parallel_e"] = parallel_e
    route.write_json(out / "design.json", design)
    route.write_json(out / "balance.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--liberty", type=Path, default=Path(
        os.environ.get("SKY130HD", route.OPENROAD / "test/sky130hd")) / mapper.TT)
    parser.add_argument("--early-e", nargs="+", type=int, required=True, help="first bank E on the first buffer")
    parser.add_argument("--fast-a", nargs="+", type=int, required=True, help="first bank FAST on the first branch")
    parser.add_argument("--late1", nargs="+", type=int, default=[], help="output bank E on the second buffer")
    parser.add_argument("--parallel-e", nargs="+", type=int, default=[], help="first bank E on a third parallel branch")
    report = remap(**vars(parser.parse_args()))
    print(report["mapped_sha256"])


if __name__ == "__main__":
    main()
