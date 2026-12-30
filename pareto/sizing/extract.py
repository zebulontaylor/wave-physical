"""Estimate TT gate sizing deltas on the routed tile at fixed parasitics."""

from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
EDA = ROOT.parent / "wave-eda"
sys.path.insert(0, str(EDA))
from balance.physical import PREFIX, CORNERS, check_arcs, check_annotation, digest, read

TOP = "tiledcompact_wave"
TT = CORNERS[0]
TRIALS = ROOT / "build/trials"
KINDS = r"(?:xor2|xnor2|a22oi|o22ai|and2|nand2|nor2)"


def classes(cells):
    """Perturb disjoint logic cones together, then measure each replica separately."""
    drivers, sinks = {}, defaultdict(set)
    candidates = []
    for name, gate in cells.items():
        for pin, (bit,) in gate["connections"].items():
            if pin == "CLK":
                continue
            if gate["port_directions"][pin] == "output":
                drivers[bit] = name
            else:
                sinks[bit].add(name)
        if re.fullmatch(PREFIX + KINDS + "_1", gate["type"]):
            candidates.append(name)
    src, dst = defaultdict(set), defaultdict(set)
    for bit, owner in drivers.items():
        dst[owner].update(sinks[bit])
        for sink in sinks[bit]:
            src[sink].add(owner)

    batches = []
    for name in sorted(candidates):
        # Changed input capacitance affects each parent, including the
        # parent's other fanouts. Output slew changes the next cell.
        affected = {name} | src[name] | dst[name]
        for parent in src[name]:
            affected.update(dst[parent])
        for used, group in batches:
            if not used.intersection(affected):
                break
        else:
            used, group = set(), {}
            batches.append((used, group))
        used.update(affected)
        group[name] = affected
    return [group for _, group in batches]


def run(route, trial, swaps):
    lib = Path(os.environ["SKY130HD"]).resolve() / (PREFIX + TT + ".lib")
    for f in (route / "routed.v", route / "routed.spef", lib):
        if digest(f) != trial["sha256"][f.name]:
            raise ValueError(f"changed input {f}")
    text = (route / "routed.v").read_text()
    for name, (old, new) in swaps.items():
        match = old + " " + name + " ("
        if text.count(match) != 1:
            raise ValueError(f"missing {name}")
        text = text.replace(match, new + " " + name + " (")
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "probe.v").write_text(text)
        script = EDA / "balance/arcs.tcl"
        (work / "probe.tcl").write_text(f'source "{script}"\n'
            'report_parasitic_annotation -report_unannotated > annotation.rpt\n')
        env = dict(os.environ, TOP=TOP, LIB=str(lib), NETLIST="probe.v",
                   PARASITICS=str(route / "routed.spef"))
        status = subprocess.run(["sta", "-threads", "1", "-no_init", "-exit", "probe.tcl"],
                                cwd=work, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if status.returncode or "Warning:" in status.stdout or "Error:" in status.stdout:
            raise ValueError(status.stdout[-1000:])
        check_annotation(work / "annotation.rpt")
        rows = (work / "arcs.tsv").read_text().splitlines()
        check_arcs(rows, (work / "library.tsv").read_text().splitlines())
        return rows


def arcs(rows):
    """Keep arc delay differences separate for every input/output polarity."""
    values = {}
    for line in rows:
        a, b, kind, e, l, off, lo, hi = line.split("\t")
        if kind not in ("wire", "combinational", "Reg Clk to Q"):
            continue
        key = a, b, kind, e, l
        if key in values or off != "0":
            raise ValueError(f"ambiguous arc {key}")
        values[key] = float(lo) * 1e12, float(hi) * 1e12
    return values


def collect(tag, output, drive=2):
    base = TRIALS / tag
    route = base / "route" / TOP
    trial = read(route / "trial.json")
    mapped = base / TOP / "mapped.json"
    if digest(mapped) != trial["sha256"]["mapped.json"]:
        raise ValueError("mapping differs")
    cells = read(mapped)["modules"][TOP]["cells"]
    batches = classes(cells)
    baseline = arcs(run(route, trial, {}))
    result = {}
    for i, group in enumerate(batches):
        print(tag, drive, i, len(group), "/", len(batches), flush=True)
        changed = {}
        for name in group:
            old = cells[name]["type"]
            changed[name] = old, old[:-1] + str(drive)
        probe = arcs(run(route, trial, changed))
        if baseline.keys() != probe.keys():
            raise ValueError("coverage changed after resizing")
        owners = {gate: name for name, affected in group.items() for gate in affected}
        for name in group:
            result[name] = dict(resize=changed[name][1], changes=[])
        for k, baseval in baseline.items():
            src, dst, kind, _, _ = k
            owner = owners.get(src.split("/")[0])
            if owner is None:
                continue
            delta = [j - i for i, j in zip(baseval, probe[k])]
            if max(map(abs, delta)) > 0.01:
                result[owner]["changes"].append([*k, *delta])
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(dict(tag=tag, drive=drive, seed_sha256=digest(route / "trial.json"),
                                      candidates=result)) + "\n")


if __name__ == "__main__":
    for tag in sys.argv[1:]:
        collect(tag, ROOT / f"build/pareto/sizing/{tag}_2.json")
