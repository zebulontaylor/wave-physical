"""Place and route a pulse graph whose timing sinks are selected per gate."""

from pathlib import Path
from tempfile import TemporaryDirectory

from surfing.compile_route import execute, route
from surfing.compile_route.planner import Recipe


def prepare(path, lower, vectors, *, selection, recipe=Recipe(), spread=False,
            partition=False, wire_control=None):
    """Use the selected LEF masters for row sizing, placement and the signal graph."""
    if selection is None:
        raise ValueError("expected a FAST assignment")
    return route.prepare(path, lower, vectors, selection=selection, recipe=recipe, spread=spread,
                         partition=partition, wire_control=wire_control)


def run(path, lower, vectors, *, selection, recipe=Recipe(), inputs_only=False, spread=False,
        guides=False, stagnation=0, timeout=execute.TIMEOUT, lock_timeout=execute.LOCK_TIMEOUT,
        drt_iterations=None, partition=False, wire_control=None, guide_control=None,
        ripup=False, ripup_batch=False):
    """Stage one layout or run it under the shared route lock and audit its SPEF."""
    if type(stagnation) is not int or (stagnation and stagnation < 3):
        raise ValueError("stagnation requires at least three passes or zero to disable it")
    d, layout = prepare(path, lower, vectors, selection=selection, recipe=recipe, spread=spread,
                        partition=partition, wire_control=wire_control)
    execute.route(path, layout.graph, inputs_only=inputs_only, timeout=timeout,
                  guides=guides, guide_control=guide_control, ripup=ripup, ripup_batch=ripup_batch,
                  stagnation=stagnation,
                  lock_timeout=lock_timeout, drt_iterations=drt_iterations)
    if not inputs_only:
        try:
            route.write(path/"audit.json", route.validate(path, d, layout))
            execute.finish(path)
        except Exception as error:
            execute.record_failure(path, error)
            raise
    return d, layout


def check(path, lower, vectors, *, selection, recipe=Recipe(), spread=False, guides=False,
          drt_iterations=None, partition=False, wire_control=None, guide_control=None,
          ripup=False, ripup_batch=False):
    """Rebuild the physical inputs and verify any completed route against them."""
    with TemporaryDirectory() as tmp:
        target = Path(tmp)/"inputs"
        d, layout = run(target, lower, vectors, selection=selection, recipe=recipe,
                        inputs_only=True, spread=spread, guides=guides, drt_iterations=drt_iterations,
                        partition=partition, wire_control=wire_control, guide_control=guide_control,
                        ripup=ripup, ripup_batch=ripup_batch)
        for item in target.iterdir():
            if item.read_bytes() != (path/item.name).read_bytes():
                raise ValueError(f"regenerated {item.name} differs")
    products = ("execution.json", "openroad.log", "inputs.json", "placed.def", "routed.def",
                "routed.spef", "results.json", "audit.json")
    if any((path/name).exists() for name in products):
        if not (path/"execution.json").is_file():
            raise ValueError("missing execution record for the requested route")
        route.verify_audit(path, d, layout)
