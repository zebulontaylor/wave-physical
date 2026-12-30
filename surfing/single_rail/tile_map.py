"""Connect four routed single-rail dots to the shared operands of a 2×2 tile."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import tarfile

from . import map as mapper


ARCHIVE = Path(__file__).with_name("evidence") / "lean2.tar.xz"
INPUTS = [f"{port}{i}" for port in ("rows", "cols") for i in range(32)]
OUTPUTS = [f"sums{i}" for i in range(40)]


def netlist(design):
    controls = design["phases"] + design["evaluates"]
    return mapper.verilog("dot4_sr", design["inputs"] + controls,
                          design["outputs"], design["cells"])


def load_dot(path):
    """Read the mapping in place and check it against the recorded route."""
    with tarfile.open(path) as archive:
        summary = json.load(archive.extractfile("route/summary.json"))
        if summary["routed"] is not True or summary["drc"] or summary["antennas"]:
            raise ValueError("expected a clean routed dot")
        mapping = {name: archive.extractfile(name).read() for name in ("design.json", "mapped.v")}
        for name, data in mapping.items():
            if (sha256(data).hexdigest() != summary["sha256"][name]
                    or archive.extractfile("route/" + name).read() != data):
                raise ValueError(f"{name} differs from the recorded route")
        dot = json.loads(mapping["design.json"])
        if (netlist(dot).encode() != mapping["mapped.v"]
                or dot["sha256"]["mapped.v"] != summary["sha256"]["mapped.v"]
                or dot["sha256"][mapper.TT] != summary["platform_sha256"][mapper.TT]):
            raise ValueError("dot mapping differs from the recorded route")
    if dot["inputs"] != mapper.INPUTS or dot["outputs"] != mapper.OUTPUTS:
        raise ValueError("expected two 16-bit operands and a 10-bit sum")
    stages = range(len(dot["banks"]))
    if (not stages or dot["phases"] != [f"phase{i}" for i in stages]
            or dot["evaluates"] != [f"eval{i}" for i in stages]):
        raise ValueError("expected separate FAST and E roots for each bank")
    counts = Counter(c["stage"] for c in dot["cells"] if c["type"] == mapper.RELAY)
    if counts != {i: b["relays"] for i, b in enumerate(dot["banks"])} or not all(counts.values()):
        raise ValueError("dot relay counts differ from the bank inventory")
    return dot


def lean_dot():
    return load_dot(ARCHIVE)


def assemble(dot):
    """Pack rows in the low 32 bits and columns in the high 32 bits."""
    controls = dot["phases"] + dot["evaluates"]
    cells = []
    for index in range(4):
        row, col = divmod(index, 2)
        prefix = f"d{index}_"
        ports = {name: name for name in controls}
        ports.update({f"a{i}": f"rows{16 * row + i}" for i in range(16)})
        ports.update({f"b{i}": f"cols{16 * col + i}" for i in range(16)})
        ports.update({f"sum{i}": f"sums{10 * index + i}" for i in range(10)})
        for cell in dot["cells"]:
            pins = {pin: ports.get(net, prefix + net) for pin, net in cell["pins"].items()}
            cells.append(dict(cell, name=prefix + cell["name"], pins=pins))

    banks = [dict(bank, relays=4 * bank["relays"]) for bank in dot["banks"]]
    return dict(inputs=INPUTS, outputs=OUTPUTS, phases=dot["phases"],
                evaluates=dot["evaluates"], cells=cells, banks=banks,
                depth_limit=dot["depth_limit"])


def emit(out, tile):
    """Write the mapped graph and its Verilog to a fresh build directory."""
    mapped = netlist(tile).encode()
    tile["sha256"]["mapped.v"] = sha256(mapped).hexdigest()
    out.mkdir(parents=True, exist_ok=True)
    if (out / "design.json").exists() or (out / "mapped.v").exists():
        raise FileExistsError(f"choose a fresh output directory instead of {out}")
    (out / "mapped.v").write_bytes(mapped)
    (out / "design.json").write_text(json.dumps(tile, indent=2) + "\n")
    return tile


def compile_tile(out, archive=ARCHIVE):
    archive = Path(archive)
    dot = load_dot(archive)
    tile = assemble(dot)
    tile["sha256"] = {**dot["sha256"], archive.name: sha256(archive.read_bytes()).hexdigest()}
    return emit(out, tile)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--archive", type=Path, default=ARCHIVE, help="routed dot archive")
    args = parser.parse_args()
    tile = compile_tile(args.out, args.archive)
    print(f"{len(tile['cells'])} cells, {len(tile['inputs'])} inputs, {len(tile['outputs'])} outputs")
    print(tile["banks"])


if __name__ == "__main__":
    main()
