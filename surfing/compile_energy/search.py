"""Choose a compiled TT logic library on training energy and test one frozen read."""

import argparse
import json
from pathlib import Path

from surfing.compile.emit import vectors
from .profile import run


def footprint(report, lef):
    """Sum drawn cell areas for a trial, including the fixed timing and I/O library."""
    root = Path(__file__).resolve().parents[1]
    logic = (lef or root/"cell_shrink/folded.lef").with_suffix(".json")
    cells = json.loads((root/"autocell/narrow.json").read_text())["cells"]
    cells.update(json.loads(logic.read_text())["cells"])
    return round(sum(n*cells[k]["area_um2"] for k, n in report["cells"].items()), 4)


def select(reports):
    """Compare identical traffic. A bad internal pulse vetoes the entire burst."""
    first = reports[0]
    for r in reports:
        if any(r[k] != first[k] for k in
               ("graph_sha256", "expected", "source", "supply_v", "corner", "data_offset_ps")):
            raise ValueError("different circuit or stimulus in profile comparison")
    passing = [i for i, r in enumerate(reports) if r["verdict"] == "pass" and not r["errors"]]
    return min(passing, key=lambda i: reports[i]["energy_pj"], default=None)


def search(graph, train, holdout, libraries, out):
    if {w for w, _ in train}.intersection(w for w, _ in holdout):
        raise ValueError("training and holdout words overlap")
    profiles = [None, *libraries]
    names = ["folded", *(p.stem for p in libraries)]
    if len(set(names)) != len(names):
        raise ValueError("use distinct library names")
    out.mkdir(parents=True)
    reports = [run(graph, train, out/f"trial_{i}", lef) for i, lef in enumerate(profiles)]
    index = select(reports)
    result = {"selected": index, "trials": [
        dict(profile=r["profile"], verdict=r["verdict"], read_ps=r["read_ps"],
             cell_area_um2=footprint(r, lef), graph_sha256=r["graph_sha256"],
             energy_pj=r["energy_pj"], deck_sha256=r["deck_sha256"],
             includes_sha256=r["includes_sha256"]) for r, lef in zip(reports, profiles, strict=True)]}
    (out/"selection.json").write_text(json.dumps(result, indent=2)+"\n")
    if index is None:
        return False
    # A holdout failure cannot trigger another library or read-phase search.
    trial = reports[index]
    test = run(graph, holdout, out/"holdout", profiles[index], trial["read_ps"])
    if test["includes_sha256"] != trial["includes_sha256"]:
        raise ValueError("library changed after selection")
    if test["verdict"] != "pass":
        return False
    print(test["profile"], test["read_ps"], "ps", test["energy_pj"]/len(holdout), "pJ/result")
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("graph", type=Path)
    parser.add_argument("train", type=Path)
    parser.add_argument("holdout", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("libraries", type=Path, nargs="+", help="LEFs with matching SPICE and JSON")
    args = parser.parse_args()
    ok = search(json.loads(args.graph.read_text()), vectors(args.train), vectors(args.holdout),
                args.libraries, args.out)
    raise SystemExit(int(not ok))
