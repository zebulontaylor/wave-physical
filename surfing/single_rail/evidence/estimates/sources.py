"""Check the driver-load estimate from wave-physical.

python3 -B surfing/single_rail/evidence/estimates/sources.py

Pass --tt with the routed Liberty path to verify the five pin loads.
Pass --write to regenerate sources.json after changing the comparison.
"""

import argparse
from hashlib import sha256
import json
from math import fsum, isclose
from pathlib import Path
import re
import sys
import tarfile

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from surfing.single_rail import tile_vectors
from surfing.wires.report import digest, extract


HERE = Path(__file__).resolve().parent
TT = "sky130_fd_sc_hd__tt_025C_1v80.lib"
TT_HASH = "92eb4e93a3d4c2563018ac81cdec2f02fdeaced9b39337ed5c141fa63e0ad8f8"
PINS = {"and2_1/A": 1.462, "and2_1/B": 1.496, "nand2_1/A": 2.315,
        "nand2_1/B": 2.324, "clkbuf_4/A": 2.106}
ROUTES = {"P15": "lean2", "P23": "cut3direct", "P24-P26, P29": "carry5",
          "P27-P28": "near_ns/rapid", "P30": "near_ns/short",
          "P15 tile": "tile_lean2", "P24 tile": "tile_split"}
TRIALS = {"look": "near_ns/look"}
START = 3
VDD = 1.8


def check_pins(path):
    if digest(path) != TT_HASH:
        raise ValueError("expected the routed TT Liberty")
    cells = path.read_text().split('    cell ("sky130_fd_sc_hd__')
    for name, value in PINS.items():
        cell, pin = name.split("/")
        block, = [s for s in cells if s.startswith(cell + '"')]
        port = block.split(f'        pin ("{pin}")', 1)[1].split("        pin (", 1)[0]
        cap, = re.findall(r"^            capacitance : ([\d.eE+-]+);", port, re.M)
        if not isclose(float(cap) * 1000, value):
            raise ValueError(f"wrong TT capacitance on {name}")


def routed_inputs(path):
    with tarfile.open(path) as bundle:
        route = json.load(bundle.extractfile("route/summary.json"))
        if (not route["routed"] or route["drc"] or route["antennas"]
                or route["platform_sha256"][TT] != TT_HASH):
            raise ValueError(f"expected a clean TT route in {path}")

        def read(name):
            data = bundle.extractfile("route/" + name).read()
            if sha256(data).hexdigest() != route["sha256"][name]:
                raise ValueError(f"changed {name} in {path}")
            return data

        design = json.loads(read("design.json"))
        nets = json.loads(read("nets.json"))
        rc, _ = extract(read("design.spef").decode(), nets)
        if rc != json.loads(read("rc.json")):
            raise ValueError(f"wire loads differ from the SPEF in {path}")
    return design, nets, rc


def estimate(name, vectors):
    path = HERE.parent / (name + ".tar.xz")
    design, nets, rc = routed_inputs(path)
    tile = len(design["inputs"]) == 64
    words = vectors["tile" if tile else "dot"]
    ports = [f"{bus}{i}" for bus in (("rows", "cols") if tile else ("a", "b"))
             for i in range(32 if tile else 16)]
    if design["inputs"] != ports or len(words) != 12:
        raise ValueError("unexpected input order or burst length")
    count = len(words) - START
    groups = {"data": ports, "FAST": design["phases"], "E": design["evaluates"]}
    if groups["FAST"] != ["phase0", "phase1"] or groups["E"] != ["eval0", "eval1"]:
        raise ValueError("expected two FAST and two E roots")
    loads = {}
    for group, roots in groups.items():
        for index, net in enumerate(roots):
            sinks = {c["name"] + ":" + p: c["type"] + "/" + p
                     for c in design["cells"] for p, wire in c["pins"].items() if wire == net}
            if nets[net] != {net: "output", **dict.fromkeys(sinks, "input")}:
                raise ValueError(f"incorrect root connections for {net}")
            rises = count
            if group == "data":
                mask = 1 << index
                rises = sum(bool(words[i] & ~words[i-1] & mask) for i in range(START, len(words)))
            loads[net] = dict(rises=rises, gate_ff=fsum(PINS[pin] for pin in sinks.values()),
                              ground_ff=rc[net]["ground_ff"], coupling_ff=rc[net]["coupling_ff"])

    def charge(roots):
        values = {k: fsum(loads[n][k] * loads[n]["rises"] for n in roots) / count
                  for k in ("gate_ff", "ground_ff", "coupling_ff")}
        return dict(rises=sum(loads[n]["rises"] for n in roots), **values,
                    charged_ff=fsum(values.values()))

    groups.update({n: [n] for n in design["phases"] + design["evaluates"]})
    totals = charge(loads)
    energy = {str(factor): round(VDD**2 * (totals["gate_ff"] + totals["ground_ff"]
                                           + factor * totals["coupling_ff"]), 6)
              for factor in (0, 1, 2)}
    def rounded(row):
        return {k: round(v, 6) for k, v in row.items()}

    return dict(archive=path.relative_to(HERE.parent).as_posix(), archive_sha256=digest(path),
                groups={k: rounded(charge(v)) for k, v in groups.items()}, total=rounded(totals),
                fj_per_result_by_coupling_multiplier=energy)


def record():
    fresh = HERE.parents[2] / "compile_dot/fast/fresh.hex"
    dot = [int(row.split()[0], 16) for row in fresh.read_text().splitlines()]
    tile = [word for word, _ in tile_vectors.stimuli()["fresh"]]
    if [w & 0xffff | (w >> 32 & 0xffff) << 16 for w in tile] != dot:
        raise ValueError("tile dot (0, 0) differs from the fresh operands")
    vectors = dict(dot=dot, tile=tile)
    return dict(model="Ideal source charging only. Count data rises at launch and one rise per "
                "FAST and E root per period. Average the charged TT pin and wire loads over "
                "the matched periods. Multiply by V squared. Treat incident coupling as a "
                "grounded load at 1x and vary it from 0x to 2x. The rise counts cover all nine "
                "periods. The fF values are means per period. FAST and E each include both "
                "bank roots. The estimate excludes driver losses, phase generation and receiving "
                "logic. VDD energy is measured separately.",
                liberty=TT, liberty_sha256=TT_HASH, pin_ff=PINS, supply_v=VDD, temperature_c=25,
                fresh_hex=dict(dot=[f"{w:08x}" for w in dot], tile=[f"{w:016x}" for w in tile]),
                first_launch=START, periods=len(dot)-START,
                standard_burst_routes={k: estimate(v, vectors) for k, v in ROUTES.items()},
                trial_routes={k: estimate(v, vectors) for k, v in TRIALS.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tt", type=Path)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    if args.tt:
        check_pins(args.tt)
    result = record()
    output = HERE / "sources.json"
    if args.write:
        output.write_text(json.dumps(result, indent=2) + "\n")
    elif json.loads(output.read_text()) != result:
        raise ValueError("source estimates differ from the saved comparison")
    print("Checked source loads on", len(ROUTES) + len(TRIALS), "routes")
