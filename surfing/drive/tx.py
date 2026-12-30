"""Add parallel final inverters to heavily loaded dual-rail transmitters."""
from argparse import ArgumentParser
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re

from surfing.drive.resize import PIN_FF

HERE = Path(__file__).resolve().parent
LIMIT_FF = 30.


def tx_plan(graph, rc):
    """Keep both polarities at the strength needed by the heavier output."""
    loads = {}
    for name, (kind, pins) in graph["cells"].items():
        if kind != "surf_tx":
            continue
        pair = []
        for pin in ("one", "zero"):
            net = pins[pin]
            terminals = graph["nets"][net]
            if (terminals.get(name + ":" + pin) != "output"
                    or list(terminals.values()).count("input") != len(terminals)-1):
                raise ValueError(f"wrong net for {name}:{pin}")
            ff = rc[net]["cap_ff"]
            if not isfinite(ff) or ff < 0:
                raise ValueError(f"invalid wire capacitance on {net}")
            pair.append(ff + PIN_FF*(len(terminals)-1))
        loads[name] = max(pair)
    return loads


def select(route, *, augment=False):
    route = Path(route)
    hashes = json.loads((route / "results.json").read_text())["sha256"]
    for file in ("graph.json", "rc.json", "routed.spef"):
        if sha256((route / file).read_bytes()).hexdigest() != hashes[file]:
            raise ValueError(f"stale transmitter input {file}")
    graph, rc = (json.loads((route / s).read_text()) for s in ("graph.json", "rc.json"))
    plan = tx_plan(graph, rc)
    if not plan:
        raise ValueError("expected at least one single-pair transmitter")
    heavy = {k for k, v in plan.items() if v > LIMIT_FF}
    selected = heavy
    placement = {}
    routed = graph.get("tx_drive")
    if routed is not None:
        # A physical reroute changes capacitances. Keep the cells that were
        # placed even when a wire has since crossed the selection threshold.
        if graph["tx_sha256"] != sha256((HERE / "tx.lef").read_bytes()).hexdigest():
            raise ValueError("transmitter abstract differs from the route")
        selected = set(routed)
        priced = {k for k, name in graph["physical_kinds"].items() if name == "surf_tx_drive"}
        if len(selected) != len(routed) or not selected <= plan.keys() or selected != priced:
            raise ValueError("routed transmitter selection and physical cells disagree")
        placement["routed_tx"] = sorted(selected)
        if augment:
            placement["extra_tx"] = sorted(heavy - selected)
            selected |= heavy
    elif augment:
        raise ValueError("additional drive needs a routed transmitter selection")
    changed = {k: round(plan[k], 6) for k in sorted(selected)}
    return dict(route=route.name, graph_sha256=hashes["graph.json"],
                spef_sha256=hashes["routed.spef"], rc_sha256=hashes["rc.json"],
                single_pair=len(plan), pin_estimate_ff=PIN_FF, tx_limit_ff=LIMIT_FF,
                tx_drive_ff=changed, **placement)


def resize_tx(d, route, *, extracted=False, augment=False):
    """Change only single-pair transmitters on a previously annotated route."""
    plan = select(route, augment=augment)
    ann = d["annotation"]
    if any(plan[k] != ann[k] for k in ("graph_sha256", "spef_sha256")):
        raise ValueError("transmitter plan and annotated route differ")
    if "tx_drive_ff" in ann:
        raise ValueError("transmitter drive already changed")
    layout_io = ann.get("layout_cells") == "all"
    extracted = extracted or layout_io or ann.get("drive_cells") == "extracted"
    reference = "support.spice" if layout_io else "io.spice"
    library = "tx_layout.spice" if extracted else "tx.spice"
    substitute = "surf_tx_drive" if extracted else "drive_tx"
    remaining = set(plan["tx_drive_ff"])
    lines = []
    for line in d["deck"].splitlines():
        if line == f'.include "{reference}"':
            lines.append(line)
            line = f'.include "{library}"'
        elif re.match(r"^Xtx[0-9]+\s", line, re.I):
            cell = line.split()[0].lower()
            if cell in remaining:
                if not line.endswith(" surf_tx"):
                    raise ValueError(f"unexpected transmitter at {cell}")
                remaining.remove(cell)
                line = line.removesuffix(" surf_tx") + " " + substitute
        lines.append(line)
    if remaining or lines.count(f'.include "{library}"') != 1:
        raise ValueError("incomplete transmitter drive assignment")
    annotation = dict(ann, tx_drive_ff=plan["tx_drive_ff"], tx_limit_ff=LIMIT_FF,
                      tx_drive_sha256=sha256((HERE / library).read_bytes()).hexdigest())
    if plan.get("routed_tx") != ann.get("routed_tx"):
        raise ValueError("routed transmitters differ from wire annotation")
    if augment:
        annotation["extra_tx"] = plan["extra_tx"]
    result = dict(d, deck="\n".join(lines)+"\n", annotation=annotation)
    if extracted:
        from surfing.layout.deck import shared
        result["cell_files"] = {**d.get("cell_files", {}),
                                library: shared((HERE / library).read_text())}
    else:
        result["libs"] = [*d["libs"], f"drive/{library}"]
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("route", type=Path)
    parser.add_argument("--augment", action="store_true", help="also size newly overloaded transmitters")
    options = parser.parse_args()
    print(json.dumps(select(options.route, augment=options.augment), indent=2, allow_nan=False))
