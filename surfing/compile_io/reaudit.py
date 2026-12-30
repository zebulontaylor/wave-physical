"""Rebuild a registered audit in a new directory after an audit-only failure."""

from argparse import ArgumentParser
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from surfing.compile_route import execute, execution_report
from surfing.wires.report import digest
from . import route


def replay(source, lower, destination, *, weak=False):
    """Leave the failed run untouched. Require the same input deck, DEF and extracted wires."""
    history = execution_report.trace(source)
    last = history["attempts"][-1]
    if history["status"] != "failed" or last["phase"] != "audit" or last["exit_code"] != 0:
        raise ValueError("expected a completed extraction with an audit failure")
    original = source/"attempts"/str(len(history["attempts"]))/source.name
    state = execute._load(original)
    execute._check_outputs(original, state)
    if destination.exists() or destination.name != source.name:
        raise ValueError("use a fresh directory with the original route name")
    recipe = json.loads((original/"recipe.json").read_text())
    recipe["recipe"] = route.Recipe(**recipe["recipe"])
    if recipe.get("wire_control"):
        recipe["wire_control"] = original/"wire_control.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as tmp:
        work = Path(tmp)/source.name
        work.mkdir()
        for file in original.iterdir():
            if file.is_symlink() or not file.is_file():
                raise ValueError("expected only ordinary physical artifacts")
            copyfile(file, work/file.name)
        copyfile(source/"attempts.json", work/"failed_attempts.json")
        copyfile(original/"execution.json", work/"failed_execution.json")
        d, layout, graph = route.prepare(Path(tmp)/"rebuilt", lower, work/"training.hex",
                                         weak=weak, **recipe)
        if graph != json.loads((work/"graph.json").read_text()):
            raise ValueError("reconstructed physical graph differs")
        execute._extraction(work, graph)
        execute._check_outputs(work, state)
        audit = route.validate(work, d, layout, edge_grid=recipe["edge_grid"])
        route.core.write(work/"audit.json", audit)
        state.update(status="extracted", previous_audit=dict(
            error=state.pop("error"), failure_type=state.pop("failure_type"),
            sha256={f:digest(work/f) for f in ("failed_execution.json", "failed_attempts.json")}))
        execute._save(work, state)
        execute.finish(work)
        route.check(work, lower, work/"training.hex", weak=weak, **recipe)
        work.rename(destination)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("graph", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--weak", action="store_true")
    args = parser.parse_args()
    replay(args.source, args.graph, args.out, weak=args.weak)
