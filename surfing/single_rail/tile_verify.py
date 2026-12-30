"""Prove the shared-input tile's settled arithmetic against wave-array.

Run from wave-physical with Yosys and ABC on PATH. Pass a directory with
mapped.v and design.json, followed by a fresh directory for the proof.
"""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import random
import subprocess
import tarfile

from . import compact, map as mapper, tile_map, tile_vectors


CONTROLS = ["phase0", "phase1", "eval0", "eval1"]
SEED = 15
RANDOM_WORDS = 10_000
TILE_RTL = compact.RTL.with_name("tiledcompact.sv")
SOURCES = (mapper.RTL, compact.RTL, TILE_RTL, TILE_RTL.parents[1] / "formal/compact.py")
PROOF_FILES = (
    "mapped.v", "small.lib", "collapsed.v", "registers.v", "proof.ys",
    "ref.blif", "mapped.blif", "cec.log", "weights.log", "products.log",
    "original.v", "products.v", "source.v", "reference.ys", "original.blif", "products.blif",
)


def relay_count(design):
    """Check the cut against the cells before using its size in the proof."""
    banks = design["banks"]
    counts = Counter(cell["stage"] for cell in design["cells"] if cell["type"] == mapper.RELAY)
    expected = {stage: bank["relays"] for stage, bank in enumerate(banks)}
    if len(banks) != len(design["phases"]) or counts != expected:
        raise ValueError("relay counts differ from tile banks")
    return sum(counts.values())


def check_wiring(design):
    """Trace every result back through D to exactly one row and one column."""
    if (design["inputs"] != tile_map.INPUTS or design["outputs"] != tile_map.OUTPUTS
            or design["phases"] + design["evaluates"] != CONTROLS):
        raise ValueError("unexpected tile port order")
    relay_count(design)
    last_stage = len(design["banks"]) - 1
    sources = {name: {name} for name in tile_map.INPUTS + CONTROLS}
    relays = {}
    for cell in design["cells"]:
        kind, pins = cell["type"], cell["pins"]
        output = mapper.output_pin(kind)
        net = pins[output]
        if net in sources:
            raise ValueError(f"multiple drivers for {net}")
        if kind == mapper.RELAY:
            if cell["stage"] == last_stage:
                relays[net] = cell["name"]
            sources[net] = sources[pins["D"]]
        else:
            sources[net] = set().union(*(sources[wire] for pin, wire in pins.items()
                                        if pin != output))
    for index in range(4):
        row, col = divmod(index, 2)
        expected = set(tile_map.INPUTS[16*row:16*row+16] +
                       tile_map.INPUTS[32+16*col:48+16*col])
        outputs = tile_map.OUTPUTS[10*index:10*index+10]
        if set().union(*(sources[net] for net in outputs)) != expected:
            raise ValueError(f"wrong input cone for sum {index}")
        if any(net not in relays for net in outputs):
            raise ValueError(f"missing output relay for sum {index}")
    return [relays[net] for net in tile_map.OUTPUTS]


def write_models(out):
    """Wrap all scalar ports in the packed tile interface and expose the relay D path."""
    # The lean and split-carry dots use the same frozen gate functions.
    with tarfile.open(tile_map.ARCHIVE) as archive:
        (out / "small.lib").write_bytes(archive.extractfile("small.lib").read())
    ports = [f".{name}{bit}({name}[{bit}])" for name, width in
             (("rows", 32), ("cols", 32), ("sums", 40)) for bit in range(width)]
    ports.extend(f".{control}(1'b0)" for control in CONTROLS)
    (out / "collapsed.v").write_text(f"""module pulse_relay(input D, E, FAST, output X);
assign X = D;
endmodule
module tile(input [31:0] rows, cols, output [39:0] sums);
dot4_sr dut({', '.join(ports)});
endmodule
""")


def prove(out, design):
    # The weighted product proof covers the complete packed RTL tile.
    # The original dot4 has the same four unsigned products and full sum.
    (out / "source.v").write_text(compact.source())
    compact.prove_reference(out)
    if "tiledcompact_wave weighted product identity proved" not in (out / "weights.log").read_text():
        raise ValueError("missing compact tile arithmetic proof")
    write_models(out)
    (out / "registers.v").write_text("""(* techmap_celltype = "$dff" *)
module transparent #(parameter WIDTH=1, CLK_POLARITY=1)
    (input CLK, input [WIDTH-1:0] D, output [WIDTH-1:0] Q);
assign Q = D;
endmodule
""")
    mapper.yosys(out, "proof", f"""read_verilog -sv "{compact.RTL}" "{TILE_RTL}"
hierarchy -top tiledcompact_wave
proc
flatten
opt
select -assert-count 8 t:$dff
techmap -map registers.v t:$dff
select -assert-none t:$dff
delete -input tiledcompact_wave/clk
synth -top tiledcompact_wave -flatten -noabc
check -assert
abc -g NAND
write_blif -noalias ref.blif
design -reset
read_liberty small.lib
read_verilog mapped.v collapsed.v
hierarchy -check -top tile
check -assert
select -assert-count 108 dot4_sr/x:*
select -assert-count {relay_count(design)} dot4_sr/t:pulse_relay
synth -top tile -flatten -noabc
check -assert
write_blif -noalias mapped.blif
""")
    mapper.cec(out, "ref.blif", "mapped.blif", "cec.log")


def check_words(design, relays):
    """Evaluate the mapped gates independently of the Liberty models."""
    full = (1 << 64) - 1
    directed = [0, full, 0, 0x0123456789abcdef, 0xfedcba9876543210]
    for bit in range(64):
        directed.extend((1 << bit, full ^ (1 << bit)))
    rng = random.Random(SEED)
    words = directed + [rng.getrandbits(64) for _ in range(RANDOM_WORDS)]
    for index, word in enumerate(words):
        bits = mapper.evaluate(design, word)
        actual = sum(bits[name] << bit for bit, name in enumerate(relays))
        expected = tile_vectors.tile(word)
        if actual != expected:
            raise ValueError(f"word {index} {word:016x}: got {actual:010x}, expected {expected:010x}")
    return dict(directed=len(directed), random=RANDOM_WORDS, seed=SEED)


def load(variant):
    """Return the manifest and exact mapped Verilog after checking their agreement."""
    design = json.loads((variant / "design.json").read_text())
    mapped = (variant / "mapped.v").read_bytes()
    digest = sha256(mapped).hexdigest()
    if digest != design["sha256"]["mapped.v"] or mapped != tile_map.netlist(design).encode():
        raise ValueError("mapped.v differs from design.json")
    return design, mapped


def hashes(out):
    paths = [*SOURCES, *(out / name for name in PROOF_FILES)]
    return {path.name: sha256(path.read_bytes()).hexdigest() for path in paths}


def validate(path, summary, design):
    """Check the saved proof and current RTL against the tile without rerunning Yosys."""
    if (summary["verdict"] != "pass" or summary["reference"] != "tiledcompact_wave"
            or summary["relay_model"] != "X = D" or summary["dots"] != 4
            or summary["inputs"] != 64 or summary["outputs"] != 40
            or summary["words"] != dict(directed=133, random=RANDOM_WORDS, seed=SEED)):
        raise ValueError("incomplete tile proof")
    if (summary["sha256"] != hashes(path)
            or summary["sha256"]["mapped.v"] != design["sha256"]["mapped.v"]
            or (path / "mapped.v").read_bytes() != tile_map.netlist(design).encode()):
        raise ValueError("tile proof hash mismatch")
    assertion = f"select -assert-count {relay_count(design)} dot4_sr/t:pulse_relay"
    if assertion not in (path / "proof.ys").read_text().splitlines():
        raise ValueError("tile proof relay count mismatch")
    with tarfile.open(tile_map.ARCHIVE) as archive:
        if (path / "small.lib").read_bytes() != archive.extractfile("small.lib").read():
            raise ValueError("tile proof library differs from lean2")
    for name in ("cec.log", "products.log"):
        if "Networks are equivalent" not in (path / name).read_text():
            raise ValueError(f"missing equivalence result in {name}")
    if "tiledcompact_wave weighted product identity proved" not in (path / "weights.log").read_text():
        raise ValueError("missing compact tile arithmetic proof")


def verify(variant, out):
    design, mapped = load(variant)
    relays = check_wiring(design)
    out.mkdir(parents=True, exist_ok=False)
    (out / "mapped.v").write_bytes(mapped)
    prove(out, design)
    summary = dict(
        verdict="pass", inputs=64, outputs=40, dots=4, reference="tiledcompact_wave",
        relay_model="X = D", words=check_words(design, relays),
        yosys=subprocess.check_output(["yosys", "-V"], text=True).strip(),
        abc=subprocess.check_output(["yosys-abc", "-c", "version"], text=True).splitlines()[-1],
        sha256=hashes(out),
    )
    validate(out, summary, design)
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variant", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.variant, args.out), indent=2))


if __name__ == "__main__":
    main()
