"""Build and check a pulse assignment against a registered or unregistered route."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from surfing.compact_route import route as cells
from surfing.compile import emit
from surfing.compile_io import bench, interface, place, route as io
from surfing.compile_route import execute, recovery, route as core
from surfing.compile_route.planner import Recipe
from surfing.readout import registered
from surfing.registered_route.run import route_tcl
from surfing.wires import build, report
from . import bind_route, regroup


def _read(path):
    return json.loads(path.read_bytes())


def _core_files(path, d, layout):
    graph = layout.graph
    path.mkdir(parents=True)
    logic = emit.library(d["profile"], cells.DATA)
    controls = sorted(set(d["physical_kinds"].values()) - set(cells.DATA))
    support = emit.library("narrow", controls)
    alternate = logic if "sxor3" in d["physical_kinds"].values() else None
    (path/"source.spice").write_text(d["deck"])
    build.write_inputs(path, graph, graph["target_utilization"], logic, support,
                       alternate=alternate, support_names=controls)
    (path/"placement.tcl").write_text(layout.tcl())
    summary = core.placement_report(layout)
    summary["sha256"] = {f.name: report.digest(f) for f in path.iterdir()}
    core.write(path/"preflight.json", summary)
    core.read(path)
    return graph


def _options(graph):
    return dict(folded=graph["profile"] != "tight", weak=graph["profile"] == "weak")


def prepare(path, lower, vectors, control, *, cross_spines=False):
    """Recover the frozen placement. Change only connections to timing leaves."""
    recovery.verify(control)
    source = _read(control/"graph.json")
    if report.digest(lower) != source["lower_sha256"] or report.digest(vectors) != source["vectors_sha256"]:
        raise ValueError("use the exact lowering and training vectors of the measured route")
    if source["topology"] == "compiled_registered":
        settings = _read(control/"recipe.json")
        with TemporaryDirectory() as scratch:
            d, layout = core.prepare(Path(scratch)/"base", lower, vectors, **_options(source),
                                     recipe=Recipe(**settings["recipe"]), spread=settings.get("spread", False),
                                     partition=settings.get("partition", False),
                                     wire_control=control/"wire_control.json" if settings.get("wire_control") else None)
        d, layout, plan = regroup(d, layout, control=control, cross_spines=cross_spines)
        graph = place.prepare(path, d, layout)
        script = route_tcl(edge_grid=settings["edge_grid"])
    elif source["topology"] == "compiled":
        d = emit.design(_read(lower), emit.vectors(vectors), **_options(source))
        d, layout, plan = regroup(d, core.read(control), control=control, cross_spines=cross_spines)
        graph = _core_files(path, d, layout)
        script = None
    else:
        raise ValueError("expected a compiled route")
    for name in ("cells.lef", "floorplan.tcl", "placement.tcl"):
        if (path/name).read_bytes() != (control/name).read_bytes():
            raise ValueError(f"pulse assignment changed {name}")
    for name in ("physical_kinds", "cell_area_um2", "counts", "ports"):
        if graph[name] != source[name]:
            raise ValueError(f"pulse assignment changed {name}")
    core.write(path/"regroup.json", plan)
    (path/"training.hex").write_bytes(vectors.read_bytes())
    return d, layout, graph, script


def _validate(path, d, layout, graph, control):
    if graph["topology"] == "compiled_registered":
        return io.validate(path, d, layout, edge_grid=_read(control/"recipe.json")["edge_grid"])
    return core.validate(path, d, layout)


def run(path, lower, vectors, control, *, cross_spines=False, guides=False, inputs_only=True,
        stagnation=0, timeout=execute.TIMEOUT, lock_timeout=execute.LOCK_TIMEOUT):
    d, layout, graph, script = prepare(path, lower, vectors, control, cross_spines=cross_spines)
    execute.route(path, graph, inputs_only=inputs_only, guides=guides, custom_tcl=script,
                  stagnation=stagnation, timeout=timeout, lock_timeout=lock_timeout)
    if not inputs_only:
        try:
            core.write(path/"audit.json", _validate(path, d, layout, graph, control))
            execute.finish(path)
        except Exception as exc:
            execute.record_failure(path, exc)
            raise


def check(path, lower, vectors, control, *, cross_spines=False, guides=False, hardware=False):
    """Replay planning, the route checks and optional rebinding to new words."""
    training = path/"training.hex" if hardware else vectors
    with TemporaryDirectory() as scratch:
        tmp = Path(scratch)/"inputs"
        d, layout, graph, script = prepare(tmp, lower, training, control, cross_spines=cross_spines)
        execute.route(tmp, graph, inputs_only=True, guides=guides, custom_tcl=script)
        for item in tmp.iterdir():
            if (path/item.name).read_bytes() != item.read_bytes():
                raise ValueError(f"regenerated {item.name} differs")
    products = ("inputs.json", "execution.json", "openroad.log", "placed.def", "routed.def",
                "routed.spef", "results.json", "audit.json")
    if hardware or any((path/name).exists() for name in products):
        execute.verify(path)
        if _validate(path, d, layout, graph, control) != _read(path/"audit.json"):
            raise ValueError("saved audit differs from the rebuilt report")
    if hardware:
        fresh = emit.design(_read(lower), emit.vectors(vectors), **_options(graph))
        revised = bind_route(fresh, path)
        if graph["topology"] == "compiled":
            return emit.layout(revised, route=path)["annotation"]
        attached = interface.attach(revised, layout.graph)
        names, _ = registered.terminals(attached["graph"], attached["devices"])
        return bench.extracted(path, attached["graph"], names, attached["devices"])[1]
