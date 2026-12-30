"""Change only the evaluation NMOS gates driven by operand rails."""

from collections import Counter
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from surfing.lean import connected
from surfing.reference.measure import shift_readbacks

BUILD = connected.family.BUILD.parent / "lean_ocv"
EVALUATORS = {"sand": 4, "sxor": 8, "smaj": 12, "sxor3": 10}


def devices(profile):
    """Use the extracted transistor names, which change between layouts."""
    lib = connected.family.cells(**connected.family.PROFILES[profile])["dual.spice"]
    result = {}
    for subckt in lib.split(".subckt ")[1:]:
        op = subckt.split()[0]
        if op not in EVALUATORS:
            continue
        names = []
        for line in subckt.split(".ends")[0].splitlines():
            if line.startswith("M"):
                name, _, gate, _, _, model, *_ = line.split()
                if re.fullmatch("[abc][tf]", gate) and model == "sky130_fd_pr__nfet_01v8__model":
                    names.append(name.lower())
        result[op] = names
    if {op: len(set(ids)) for op, ids in result.items()} != EVALUATORS:
        raise ValueError("unexpected arithmetic stacks")
    return result


def by_row(graph):
    """Trace back both ten-bit dot products in each logical row."""
    if len(graph["outputs"]) != 40:
        raise ValueError("expected four ten-bit outputs")
    assignment = {}
    for row in (0, 1):
        cone = set(graph["outputs"][20*row:20*(row+1)])
        for node in reversed(graph["nodes"]):
            i = node["id"]
            if i in cone:
                if i in assignment:
                    raise ValueError("shared gate between rows")
                assignment[i] = row
                cone.update(node["args"])
        inputs = {graph["input_bits"][i] for i in graph["inputs"] if i in cone}
        if inputs != set(range(16*row, 16*row+16)) | set(range(32, 64)):
            raise ValueError("operand bits disagree with the row")
    if len(assignment) != len(graph["nodes"]):
        raise ValueError("gate outside both output cones")
    return assignment


def tile_offsets(graph, profile):
    stacks = devices(profile)
    rows = by_row(graph)
    shifts = {f"@m.xg{node['id']}.{fet}[delvto]": (.025, -.025)[rows[node["id"]]]
              for node in graph["nodes"] if node["op"] != "sbuf"
              for fet in stacks[node["op"]]}
    if Counter(shifts.values()) != {.025: 3032, -.025: 3032}:
        raise ValueError("incomplete cut2 arithmetic coverage")
    return shifts


def alter(deck, shifts):
    if deck.count("\ntran ") != 1 or "delvto" in deck:
        raise ValueError("expected an unmodified transient deck")
    commands = "".join(f"alter {key} = {v}\nprint {key}\n" for key, v in shifts.items())
    return deck.replace("\ntran ", "\n" + commands + "tran ")


def verify(shifts, log):
    values = shift_readbacks(log)
    if len(values) != len(shifts) or {k: float(v) for k, v in values} != shifts:
        raise ValueError(f"readback error for {len(shifts)} threshold offsets")
