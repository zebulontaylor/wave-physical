"""Compare a routed layout and a rectangle-only mask correction in the same RCX flow."""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil

from surfing.wires import report
from . import execute


SCRIPT = """set pdk $::env(SKY130HD)
read_lef $pdk/sky130hd.tlef
read_lef cells.lef
read_liberty logic.lib
read_def routed.def
if {![design_is_routed]} { error "imported DEF is not fully routed" }
write_def imported.def
define_process_corner -ext_model_index 0 X
extract_parasitics -ext_model_file $pdk/sky130hd.rcx_rules
write_spef routed.spef
"""

# A DEF patch is a rectangle relative to the preceding path point.
RECT = re.compile(r"\bNEW\s+(met\d+)\s+\(\s*(-?\d+)\s+(-?\d+)\s*\)\s+RECT\s+"
                  r"\(\s*(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s*\)")
NET = re.compile(r"(?:^|;)\s*-\s+(\w+)\s+", re.M)


def geometry(text):
    """Return the rectangle multiset and an exact non-rectangle token digest."""
    if not re.search(r"\bUNITS DISTANCE MICRONS 1000\s*;", text):
        raise ValueError("expected nanometre DEF coordinates")
    section = re.search(r"^NETS\s+\d+\s*;(.*?)^END NETS\s*$", text, re.M | re.S)
    if not section:
        raise ValueError("missing signal nets")
    data = section[1]
    rectangles = Counter()
    for net in NET.finditer(data):
        end = data.index(";", net.end())
        for patch in RECT.finditer(data, net.end(), end):
            x, y, l, b, r, t = map(int, patch.groups()[1:])
            rectangles[(net[1], patch[1], x+l, y+b, x+r, y+t)] += 1
    if sum(rectangles.values()) != len(RECT.findall(data)):
        raise ValueError("unassigned DEF rectangle")
    fixed = text[:section.start(1)] + RECT.sub(" ", data) + text[section.end(1):]
    return rectangles, sha256(" ".join(fixed.split()).encode()).hexdigest()


def expected(change):
    """Bind proposed metal, including any overlap into existing metal, to the affected net."""
    rectangles = Counter()
    for edit in change["edits"]:
        l, b, r, t = edit["rect_nm"]
        x0, y0, x1, y1 = edit["hole_nm"]
        if not (l <= x0 < x1 <= r and b <= y0 < y1 <= t):
            raise ValueError("rectangle does not cover the reported hole")
        rectangles[(edit["net"], change["layer"], l, b, r, t)] += 1
    if not rectangles:
        raise ValueError("empty repair")
    return rectangles


def compare(before, after, additions):
    original, base = geometry(before)
    revised, other = geometry(after)
    if original + additions != revised or base != other:
        raise ValueError("DEF differs outside the declared additions")


def signature(spef):
    """Keep distributed R and C entries, node identities and ordering. Omit only the date."""
    return sha256(re.sub(r"^\*DATE .*\n", "", spef, flags=re.M).encode()).hexdigest()


def delta(first, second):
    rc0, r0 = first
    rc1, r1 = second
    if rc0.keys() != rc1.keys() or r0.keys() != r1.keys():
        raise ValueError("wire graph changed")
    return dict(changed_nets=sum(rec != rc1[name] for name, rec in rc0.items()),
                changed_sinks=sum(val != r1[name] for name, val in r0.items()),
                max_abs_cap_ff=round(max(abs(v["cap_ff"]-rc1[k]["cap_ff"]) for k,v in rc0.items()), 7),
                max_abs_path_ohm=round(max(abs(v-r1[k]) for k,v in r0.items()), 7))


def run(source, patched, out):
    """Use independent OpenROAD databases for the unmodified and revised imports."""
    execute.verify(source)
    changes = json.loads((patched/"repairs.json").read_text())
    additions = expected(changes)
    inputs = json.loads((source/"inputs.json").read_text())
    env = os.environ.copy()
    pdk = Path(env["SKY130HD"]).resolve()
    env["SKY130HD"] = str(pdk)
    for name in ("sky130hd.tlef", "sky130hd.rcx_rules"):
        if report.digest(pdk/name) != inputs[name]:
            raise ValueError(f"changed {name}")
    out.mkdir(parents=True)
    paths = [out/"original", out/"filled"]
    for folder, parent, key in zip(paths, (source, patched), ("source_sha256", "repaired_sha256")):
        folder.mkdir()
        for name in ("cells.lef", "logic.lib"):
            shutil.copyfile(source/name, folder/name)
            if report.digest(folder/name) != inputs[name]:
                raise ValueError(f"changed {name}")
        shutil.copyfile(parent/"routed.def", folder/"routed.def")
        if report.digest(folder/"routed.def") != changes[key]:
            raise ValueError(f"wrong DEF for {key}")
        (folder/"route.tcl").write_text(SCRIPT)
    compare(*((p/"routed.def").read_text() for p in paths), additions)
    with execute._exclusive(execute.LOCK_TIMEOUT) as lock:
        for folder in paths:
            if execute._invoke(folder, env, lock, 120):
                raise ValueError(f"import failed, see {folder}/openroad.log")
    compare(*((p/"imported.def").read_text() for p in paths), additions)
    graph = json.loads((source/"graph.json").read_text())
    summary = dict(repairs=changes, source_audit_sha256=report.digest(source/"audit.json"),
                   platform={n: inputs[n] for n in execute.PLATFORM}, imports={})
    extracted, signatures = {}, {}
    for folder in [source, *paths]:
        name = "routed" if folder == source else folder.name
        log = (folder/"openroad.log").read_text()
        if "[ERROR" in log or "RCX-0111" in log:
            raise ValueError(f"unclean extraction in {folder}")
        spef = (folder/"routed.spef").read_text()
        signatures[name] = signature(spef)
        extracted[name] = report.extract(spef, graph["nets"])
        rc, sinks = extracted[name]
        summary["imports"][name] = dict(
            nets=len(rc), sink_pins=len(sinks), normalized_spef_sha256=signatures[name],
            edited_nets={e["net"]:rc[e["net"]] for e in changes["edits"]},
            sha256={f:report.digest(folder/f) for f in
                    ("routed.def","routed.spef","openroad.log","route.tcl","imported.def")
                    if (folder/f).is_file()})
    summary["route_to_import"] = delta(extracted["routed"], extracted["original"])
    summary["import_to_fill"] = delta(extracted["original"], extracted["filled"])
    summary["identical_imports_except_date"] = signatures["original"] == signatures["filled"]
    (out/"comparison.json").write_text(json.dumps(summary, sort_keys=True, indent=2)+"\n")
    return summary


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for name in ("source", "patched", "out"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    result = run(args.source, args.patched, args.out)
    print(args.out/"comparison.json", result["import_to_fill"])
