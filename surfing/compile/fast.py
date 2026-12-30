"""Bind a gate-by-gate FAST assignment to the generated transistor and LEF views."""

from hashlib import sha256
import json
from pathlib import Path

from . import emit

STATIC = {"sbuf_static": "at af yt yf", "sand_static": "at af bt bf yt yf"}
LEF = Path(__file__).resolve().parents[1]/"fast_cells/static.lef"


def validate(g, selection):
    """Require an explicit, realizable master for each logic pair, including relays."""
    if (not isinstance(selection, dict) or any(type(i) is not int for i in selection)
            or selection.keys() != {n["id"] for n in g["nodes"]}):
        raise ValueError("FAST plan must cover every gate exactly once")
    static, interfaces = set(), {}
    for node in g["nodes"]:
        i, op = node["id"], node["op"]
        master = op + "_static"
        mode = selection[i]
        if master in STATIC and mode == "off":
            static.add(i)
            interfaces[master] = STATIC[master]
        elif mode != ("recharge" if master in STATIC else "weak"):
            raise ValueError(f"unsupported FAST setting {mode!r} for {op} at gate {i}")
    return static, interfaces


def design(g, rows, selection, corner="tt", **options):
    return emit.design(g, rows, corner, selection=selection, **options)


def libraries(d):
    kinds = set(d["physical_kinds"].values())
    logic = kinds.intersection(emit.ARITY)
    static = kinds.intersection(STATIC)
    views = [(emit.library("weak", logic), logic)]
    if static:
        lef = emit.check_library(LEF, static, interfaces=d["interfaces"])
        seen = set()
        for line in lef.with_suffix(".spice").read_text().splitlines():
            if line.startswith(".subckt "):
                _, name, *pins = line.split()
                if name in seen or name not in STATIC or pins != [*STATIC[name].split(), "vdd"]:
                    raise ValueError(f"wrong static cell pin order on {name}")
                seen.add(name)
        if not static <= seen:
            raise ValueError("missing selected static SPICE master")
        views.append((lef, static))
    controls = kinds - logic - static
    views.append((emit.library("narrow", controls), controls))
    return views


def check_route(graph, d):
    hashes = {p.name: sha256(p.read_bytes()).hexdigest()
              for lef, _ in libraries(d) for p in (lef, lef.with_suffix(".spice"))}
    if (graph.get("library_sha256") != hashes or graph.get("profile") != "fast"
            or graph.get("ladder") != emit.LADDER or graph.get("control_profile") != "narrow"
            or graph.get("selection") != {str(i): s for i, s in d["selection"].items()}):
        raise ValueError("route differs from the selected FAST circuit")


def load(path, g):
    """Reject stale assignments when a change in lowering reuses a gate ID."""
    plan = json.loads(path.read_text())
    if plan["graph_sha256"] != emit.graph_hash(g):
        raise ValueError("FAST plan belongs to a different graph")
    selection = {int(i): mode for i, mode in plan["selection"].items()}
    if {str(i): mode for i, mode in selection.items()} != plan["selection"]:
        raise ValueError("invalid FAST plan gate IDs")
    validate(g, selection)
    return selection


layout = emit.layout
