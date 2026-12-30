"""Retry only recognized geometric failures and retain a record of each attempt."""

from dataclasses import asdict, replace
import json

from surfing.wires.report import digest
from . import execute
from .place import NoFit
from .planner import Recipe


def step(recipe, index):
    """Add 15% of the initial row budget per retry. Vary the search even on a fixed grid."""
    return replace(recipe, utilization=recipe.utilization/(1+.15*index),
                   seed=(recipe.seed+index) % 2**31)


def _hashes(path):
    names = ("graph.json", "preflight.json", "placement.tcl", "execution.json", "openroad.log",
             "results.json", "audit.json")
    return {f: digest(path/f) for f in names if (path/f).is_file()}


def recover(path, recipe, attempts, run_one):
    """Keep each failure under attempts/. Publish only the first complete candidate."""
    if type(attempts) is not int or attempts < 1:
        raise ValueError("attempts must be a positive integer")
    if attempts == 1:
        return run_one(path, recipe)
    path.mkdir(parents=True)
    trace = dict(budget=attempts, attempts=[], status="running")

    def save():
        tmp = path/"attempts.tmp"
        tmp.write_text(json.dumps(trace, indent=2, sort_keys=True)+"\n")
        tmp.replace(path/"attempts.json")

    for i in range(attempts):
        current = step(recipe, i)
        # The SPICE annotation records the route basename. Keep it stable
        # when moving the completed result to the requested directory.
        folder = path/"attempts"/str(i+1)/path.name
        item = dict(recipe=asdict(current), directory=str(folder.relative_to(path)))
        trace["attempts"].append(item)
        save()
        try:
            run_one(folder, current)
        except Exception as error:
            eligible = isinstance(error, NoFit) or execute.retryable(folder)
            item.update(error=str(error), failure=type(error).__name__, retryable=eligible,
                        sha256=_hashes(folder))
            if not eligible or i+1 == attempts:
                trace["status"] = "failed"
                save()
                raise ValueError(f"attempt {i+1} failed, see {path/'attempts.json'}: {error}") from error
            save()
            continue
        for file in folder.iterdir():
            dest = path/file.name
            if dest.exists():
                raise ValueError(f"unexpected file in recovery directory {dest}")
            file.rename(dest)
        folder.rmdir()
        folder.parent.rmdir()
        item.update(directory=".", sha256=_hashes(path))
        trace["status"] = "routed" if (path/"audit.json").is_file() else "planned"
        save()
        return


def verify(path, requested=None):
    """Validate the deterministic retry ladder and return the selected recipe."""
    if not (path/"attempts.json").exists():
        return requested
    trace = json.loads((path/"attempts.json").read_text())
    records = trace["attempts"]
    status = "routed" if (path/"audit.json").is_file() else "planned"
    if trace["status"] != status or not 0 < len(records) <= trace["budget"]:
        raise ValueError("incomplete recovery, see attempts.json")
    recipe = requested or Recipe(**records[0]["recipe"])
    for i, item in enumerate(records):
        selected = step(recipe, i)
        final = i+1 == len(records)
        folder = path if final else path/"attempts"/str(i+1)/path.name
        if (item["recipe"] != asdict(selected) or item["sha256"] != _hashes(folder)
                or item["directory"] != str(folder.relative_to(path))):
            raise ValueError(f"attempt {i+1} inputs or outputs differ from the record")
        if not final and (not item["retryable"] or
                          (item["failure"] != "NoFit" and not execute.retryable(folder))):
            raise ValueError(f"unexpected retry after attempt {i+1}")
    return selected
