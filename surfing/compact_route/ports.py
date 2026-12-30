"""Export loaded pin paths for on-die ports and the powered boundary, if present."""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.wires import report


def pins(route):
    g = json.loads((route / "graph.json").read_text())
    results = json.loads((route / "results.json").read_text())
    for item in ("graph.json", "rc.json", "sink_r.json", "routed.spef"):
        if report.digest(route/item) != results["sha256"][item]:
            raise ValueError(f"stale {route/item}")
    nets = set(g["ports"])
    for name, (_, mapping) in g["cells"].items():
        if g["physical_kinds"].get(name, "").startswith("sky130_fd_sc_hd__"):
            nets.update(mapping.values())
    rc = json.loads((route/"rc.json").read_text())
    paths = json.loads((route/"sink_r.json").read_text())
    unloaded = {}
    if g.get("spares"):
        # The physical dummy inverters add input load only.
        from surfing.registered_route.run import capture_loads
        unloaded = {pins["Y"]: name+":Y" for name, (_, pins) in capture_loads().items()}
    rows = {}
    for net in sorted(nets):
        loads = g["nets"][net]
        source, = (p for p, d in loads.items() if d == "output")
        costs = {p: paths[p] for p, d in loads.items() if d == "input"}
        if not costs and unloaded.get(net) == source and net not in rc:
            continue
        if not costs:
            raise ValueError(f"unconnected interface wire {net}")
        if max(costs.values()) != rc[net]["max_res_ohm"]:
            raise ValueError(f"resistance mismatch on {net}")
        rows[net] = [source, rc[net]["cap_ff"], rc[net]["coupling_ff"], costs]
    return dict(routed_spef_sha256=results["sha256"]["routed.spef"],
                columns=["driver", "wire_ff", "coupling_ff", "sink_ohm"], nets=rows)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("pass one or more extracted trial directories")
    routes = [Path(s) for s in sys.argv[1:]]
    print(json.dumps({r.name: pins(r) for r in routes}, indent=2))
