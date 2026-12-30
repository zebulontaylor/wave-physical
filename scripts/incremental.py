"""Apply a replacement plan to the physical design from a completed trial."""

from pathlib import Path
import re

from equiv.check import graph
from screen import digest


def changes(before, after, plan):
    """Compare pins by driver identity since Yosys can renumber wires after every edit."""
    old, old_drivers = graph(before)
    new, drivers = graph(after)
    for name in sorted(old.keys() - new.keys()):
        yield ("remove", name)
    for name in sorted(old.keys() & new.keys()):
        if old[name] != new[name]:
            yield ("resize", name, new[name])
    for index, edit in enumerate(plan["edits"]):
        if "resize" in edit:
            continue
        anchor = edit["sink"].rsplit("/", 1)[0]
        for stage in range(edit["count"]):
            name = f"wp_delay_{index}_{stage}"
            if name not in old:
                yield ("insert", name, new[name], anchor)
    for pin, driver in sorted(drivers.items()):
        if old_drivers.get(pin) != driver:
            yield ("connect", *pin.rsplit("/", 1), *driver.rsplit("/", 1))


def write_edits(destination, before, after, plan):
    with destination.open("x") as stream:
        for row in changes(before, after, plan):
            if any(re.search(r"[\t\r\n]", field) for field in row):
                raise ValueError("invalid whitespace in physical instance or pin name")
            print(*row, sep="\t", file=stream)


def geometry(path):
    """Count placed logic and exact routed DEF records, excluding taps and fillers."""
    design = path.read_text()
    components = design.split("\nCOMPONENTS ", 1)[1].split("\nEND COMPONENTS", 1)[0]
    cells = {}
    for name, master, position in re.findall(
            r"^\s*- (\S+) (\S+).*?\+ (?:PLACED|FIXED) (.*?) ;", components, re.MULTILINE):
        if not master.startswith(("sky130_fd_sc_hd__fill_", "sky130_fd_sc_hd__tap")):
            cells[name] = (master, position)
    nets = design.split("\nNETS ", 1)[1].split("\nEND NETS", 1)[0]
    routes = {}
    for record in nets.split(";"):
        if "+ ROUTED " in record:
            routes[record.split()[1]] = record.split("+ ROUTED ", 1)[1].strip()
    return cells, routes


def measure(route, reuse):
    seed = Path(reuse["seed"]) / "route" / route.name
    if (digest(seed / "trial.json") != reuse["seed_trial_sha256"]
            or digest(seed / "routed.odb") != reuse["seed_odb_sha256"]):
        raise ValueError("seed trial changed during routing")
    # Older trials lack ODB/DEF hashes. Compare the loaded database against the
    # recorded routed netlist and layout before counting any retained geometry.
    for suffix in ("v", "def"):
        if digest(route / f"seed.{suffix}") != digest(seed / f"routed.{suffix}"):
            raise ValueError(f"seed database differs from routed.{suffix}")
    old_cells, old_routes = geometry(route / "seed.def")
    cells, routes = geometry(route / "routed.def")
    return dict(reuse, prior_cells=len(old_cells), prior_routes=len(old_routes),
                retained_cells=sum(cells.get(name) == value for name, value in old_cells.items()),
                retained_routes=sum(routes.get(name) == value for name, value in old_routes.items()))
