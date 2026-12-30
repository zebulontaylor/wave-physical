"""Build a 2×2 tile from one mapped dot product without remapping its logic."""

import argparse
from hashlib import sha256
from itertools import count
import json
from pathlib import Path

from screen import PREFIX, ROOT, digest, dump, run

KERNELS = {"tiledcsa_wave": "dot4csa_wave", "tiledcompact_wave": "dot4compact_wave"}
TILES = {kernel: top for top, kernel in KERNELS.items()}


def boundaries(module):
    """Locate one launch flop per operand bit and one capture per sum bit."""
    ports = module["ports"]
    shape = {name: (p["direction"], len(p["bits"])) for name, p in ports.items()}
    if shape != {"clk": ("input", 1), "a": ("input", 16), "b": ("input", 16),
                 "sum": ("output", 10)} or any(
            p.get("offset", 0) or p.get("upto", 0) for p in ports.values()):
        raise ValueError("unexpected dot product ports")
    bits = [bit for p in ports.values() for bit in p["bits"]]
    if len(set(bits)) != len(bits) or not all(type(bit) is int for bit in bits):
        raise ValueError("aliased or undefined kernel ports")
    operands = set(ports["a"]["bits"] + ports["b"]["bits"])
    outputs = set(ports["sum"]["bits"])
    launches, launched_q, captures = {}, set(), {}
    for name, cell in module["cells"].items():
        pins = cell["connections"]
        kind = cell["type"]
        if not kind.startswith(PREFIX) or any(
                len(pin) != 1 or type(pin[0]) is not int for pin in pins.values()):
            raise ValueError(f"unexpected mapped cell or pin at {name}")
        if kind.startswith(PREFIX + "dfxtp_"):
            if pins["CLK"] != ports["clk"]["bits"]:
                raise ValueError(f"unexpected clock at {name}")
            d, q = pins["D"][0], pins["Q"][0]
            if d in operands and d not in launches and q not in bits and q not in launched_q:
                launches[d] = name
                launched_q.add(q)
            elif q in outputs and q not in captures and d not in bits:
                captures[q] = d
            else:
                raise ValueError(f"duplicate, bypass or midpoint register at {name}")
        elif any(pin[0] in bits for pin in pins.values()):
            raise ValueError(f"combinational port connection at {name}")
    if launches.keys() != operands or captures.keys() != outputs:
        raise ValueError("incomplete kernel register banks")
    if launched_q.intersection(captures.values()):
        raise ValueError("direct launch-to-capture bypass")
    return launches


def replicate(kernel):
    """Share only launch Qs. Each dot owns every combinational and capture cell."""
    launches = boundaries(kernel)
    ids = count(2)
    cells, nets, ports = {}, {}, {}

    def allocate(name, width=1):
        bits = [next(ids) for _ in range(width)]
        nets[name] = dict(hide_name=0, bits=bits, attributes={})
        return bits

    for name, width in (("clk", 1), ("rows", 32), ("cols", 32), ("sums", 40)):
        ports[name] = dict(direction="output" if name == "sums" else "input",
                           bits=allocate(name, width))

    shared = {}
    for r in range(2):
        for c in range(2):
            prefix = f"d{r}{c}"
            wires = {}
            for port, target, index in (("clk", "clk", 0), ("a", "rows", r),
                                        ("b", "cols", c), ("sum", "sums", 2*r+c)):
                bits = kernel["ports"][port]["bits"]
                start = len(bits) * index
                wires.update(zip(bits, ports[target]["bits"][start:start+len(bits)]))

            # The first dot using a row or column owns that bank. Every other
            # copy substitutes the same Q bit before wiring any internal gates.
            skip = set()
            for d, name in launches.items():
                q = kernel["cells"][name]["connections"]["Q"][0]
                if wires[d] in shared:
                    skip.add(name)
                else:
                    shared[wires[d]] = allocate(f"launch_{wires[d]}")[0]
                wires[q] = shared[wires[d]]

            for name, cell in kernel["cells"].items():
                if name in skip:
                    continue
                pins = {}
                for pin, (bit,) in cell["connections"].items():
                    if bit not in wires:
                        wires[bit] = allocate(f"{prefix}_n{bit}")[0]
                    pins[pin] = [wires[bit]]
                cells[prefix + name] = dict(cell, connections=pins)
    return dict(attributes={"top": f"{1:032b}"}, ports=ports, cells=cells, netnames=nets)


def synthesize_tile(folder, top, template, tt, *, midpoint_bits=0):
    """Require a complete, unedited kernel trial tied to the RTL and TT library."""
    registered = top == "tiledcompact_pipe"
    source_top = "tiledcompact_wave" if registered else top
    if source_top not in KERNELS:
        raise ValueError(f"no kernel mapping for {top}")
    if type(midpoint_bits) is not int or registered != bool(midpoint_bits) or midpoint_bits < 0:
        raise ValueError("only tiledcompact_pipe requires a positive midpoint width")
    kernel = KERNELS[source_top]
    trial = template.parent / "route" / kernel / "trial.json"
    evidence = json.loads(trial.read_text())
    if evidence["top"] != kernel or evidence["delay_cells"] or (template / "plan.json").exists():
        raise ValueError(f"expected an unmodified {kernel} trial")
    rtl = ROOT.parent / "wave-array" / "rtl" / (kernel.removesuffix("_wave") + ".sv")
    netlist = (template / "mapped.json").read_bytes()
    hashes = {"mapped.json": sha256(netlist).hexdigest()}
    hashes.update({path.name: digest(path) for path in (template / "mapped.v", tt, rtl)})
    if any(evidence["sha256"][name] != value for name, value in hashes.items()):
        raise ValueError("kernel map, RTL or library differs from its trial manifest")

    from equiv.tile import prove_tile

    design = json.loads(netlist)
    modules = design["modules"]
    modules[top] = replicate(modules.pop(kernel))
    cut = {}
    if registered:
        from compact_cut import insert_cut
        cut = insert_cut(modules[top], midpoint_bits)
    dump(folder / "mapped.json", design)
    (folder / "map.ys").write_text(f"""read_json mapped.json
hierarchy -check -top {top}
check -assert
write_verilog -noattr -noexpr mapped.v
tee -o stats.json stat -json -liberty "{tt}"
""")
    run(["yosys", "map.ys"], folder, "yosys.log")
    proof = prove_tile(folder, tt, top, midpoint_bits=midpoint_bits)
    if (proof["mapped_sha256"] != digest(folder / "mapped.v")
            or proof["cells_sha256"] != hashes[tt.name]
            or proof["rtl_sha256"][rtl.name] != hashes[rtl.name]):
        raise ValueError("tile proof inputs changed during mapping")
    dump(folder / "tile_map.json", dict(top=top, kernel=kernel, kernel_sha256=hashes,
                                       rtl_equivalence=proof, **cut))


def transfer(plan, kernel_hash, tile, tile_hash, launch_drive=None):
    """Copy a kernel's delay segments onto the four matching sets of load pins."""
    kernel = plan["top"]
    if kernel not in TILES or plan["mapped_sha256"] != kernel_hash:
        raise ValueError("delay plan does not match the kernel mapping")
    if not plan["edits"] or any("resize" in edit for edit in plan["edits"]):
        raise ValueError("transfer requires a kernel plan containing only delay segments")
    edits = []
    if launch_drive is not None:
        inputs = set(tile["ports"]["rows"]["bits"] + tile["ports"]["cols"]["bits"])
        target = PREFIX + f"dfxtp_{launch_drive}"
        for name, cell in tile["cells"].items():
            if (cell["type"].startswith(PREFIX + "dfxtp_") and cell["type"] != target
                    and cell["connections"]["D"][0] in inputs):
                edits.append(dict(instance=name, resize=target))
    for prefix in ("d00", "d01", "d10", "d11"):
        for edit in plan["edits"]:
            copied = dict(edit, sink=prefix + edit["sink"])
            if "also" in edit:
                copied["also"] = [prefix + pin for pin in edit["also"]]
            edits.append(copied)
    return dict(top=TILES[kernel], mapped_sha256=tile_hash, edits=edits)


def main():
    from trial import apply_edits, read, verify_hashes

    parser = argparse.ArgumentParser(description="Transfer one dot's delays to an unedited tile.")
    parser.add_argument("--build", type=Path, required=True, help="replicated tile trial root")
    parser.add_argument("--plan", type=Path, required=True, help="single-dot delay plan")
    parser.add_argument("--launch-drive", type=int, choices=(1, 2, 4),
                        help="resize shared launch flops to this drive strength")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        plan = read(args.plan)
        top = TILES[plan["top"]]
        folder = args.build / top
        hashes = read(args.build / "route" / top / "trial.json")["sha256"]
        verify_hashes([folder / f for f in ("mapped.v", "mapped.json", "tile_map.json")], hashes)
        source = read(folder / "tile_map.json")
        if (source["kernel"] != plan["top"] or not source["rtl_equivalence"]["equivalent"]
                or source["rtl_equivalence"]["mapped_sha256"] != hashes["mapped.v"]):
            raise ValueError("expected an unedited tile built from this kernel")
        design = read(folder / "mapped.json")
        result = transfer(plan, source["kernel_sha256"]["mapped.v"], design["modules"][top],
                          hashes["mapped.v"], args.launch_drive)
        apply_edits(design, result, top, hashes["mapped.v"])
        with args.out.open("x") as out:
            json.dump(result, out, indent=2)
            out.write("\n")
    except (OSError, KeyError, ValueError, TypeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
