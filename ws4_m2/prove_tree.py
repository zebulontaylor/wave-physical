"""Check every unsigned four-nibble dot product in a bypassed comb_proof.v."""

import argparse
from graphlib import TopologicalSorter
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile


def read_netlist(netlist, liberty, folder):
    script = f"""read_liberty -ignore_miss_func "{liberty}"
read_verilog "{netlist}"
synth -top ws4_comb_proof -flatten -noabc
check -assert
write_json gates.json
"""
    subprocess.run(["yosys", "-q", "-p", script], cwd=folder, check=True)
    design = json.loads((folder / "gates.json").read_text())
    return design["modules"]["ws4_comb_proof"]


def mask(values, bit):
    """Pack one bit from each of the 256 possible low-nibble pairs."""
    words = []
    for start in range(0, 256, 64):
        word = sum(((value >> bit) & 1) << i
                   for i, value in enumerate(values[start:start + 64]))
        words.append(f"0x{word:016x}ULL")
    return "Bits{" + ", ".join(words) + "}"


def generate(module):
    ports = module["ports"]
    expected_ports = (("a", "input", 16), ("w", "input", 16), ("dot", "output", 10))
    for port, direction, width in expected_ports:
        if (ports[port]["direction"] != direction or len(ports[port]["bits"]) != width
                or ports[port].get("offset") or ports[port].get("upto")):
            raise ValueError(f"Unexpected port {port}")
    if set(ports) != {"a", "w", "dot"}:
        raise ValueError("Unexpected ports")

    # The low byte selects a[3:0] and w[3:0]. Each iteration fixes all
    # other inputs and evaluates the entire low byte in parallel.
    expressions = {"0": "Bits{}", "1": "~Bits{}"}
    dependencies = {}
    for offset, port in enumerate(("a", "w")):
        for bit, net in enumerate(ports[port]["bits"]):
            index = bit % 4 + 4 * offset
            if bit < 4:
                expressions[net] = mask(range(256), index)
            else:
                shift = 8 * (bit // 4 - 1) + index
                expressions[net] = f"broadcast((upper >> {shift}) & 1)"

    operators = {"$_AND_": "&", "$_OR_": "|", "$_XOR_": "^"}
    for cell in module["cells"].values():
        kind = cell["type"]
        if kind == "$scopeinfo":
            continue
        pins = cell["connections"]
        out, = pins["Y"]
        a, = pins["A"]
        if out in expressions:
            raise ValueError(f"Multiple drivers on {out}")
        if kind == "$_NOT_":
            expressions[out] = f"~n{a}"
            dependencies[out] = [a]
        else:
            b, = pins["B"]
            expressions[out] = f"n{a} {operators[kind]} n{b}"
            dependencies[out] = [a, b]

    order = TopologicalSorter(dependencies)
    for net in expressions:
        order.add(net)
    gates = "\n".join(f"        const Bits n{net} = {expressions[net]};"
                       for net in order.static_order())
    outputs = ", ".join(f"n{net}" for net in ports["dot"]["bits"])
    products = [(pair & 15) * (pair >> 4) for pair in range(256)]
    low_product = ",\n        ".join(mask(products, bit) for bit in range(10))
    return f"""#include <cstdint>
#include <cstdio>

using Bits = uint64_t __attribute__((vector_size(32)));

static Bits broadcast(unsigned bit) {{
    const uint64_t word = -uint64_t(bit);
    return Bits{{word, word, word, word}};
}}

static unsigned product(unsigned pair) {{
    return (pair & 15) * ((pair >> 4) & 15);
}}

int main() {{
    const Bits low_product[] = {{
        {low_product}
    }};
    for (unsigned upper = 0; upper < (1u << 24); ++upper) {{
{gates}
        const Bits dot[] = {{{outputs}}};
        const unsigned sum = product(upper) + product(upper >> 8) + product(upper >> 16);
        Bits carry{{}};
        Bits mismatch{{}};
        for (unsigned bit = 0; bit < 10; ++bit) {{
            const Bits x = low_product[bit];
            const Bits y = broadcast((sum >> bit) & 1);
            mismatch |= dot[bit] ^ x ^ y ^ carry;
            carry = (x & y) | ((x ^ y) & carry);
        }}
        for (unsigned word = 0; word < 4; ++word) {{
            if (mismatch[word]) {{
                const unsigned pair = word * 64 + __builtin_ctzll(mismatch[word]);
                unsigned actual = 0;
                for (unsigned bit = 0; bit < 10; ++bit)
                    actual |= ((dot[bit][word] >> (pair % 64)) & 1) << bit;
                const unsigned pairs = (upper << 8) | pair;
                unsigned a = 0, w = 0;
                for (unsigned lane = 0; lane < 4; ++lane) {{
                    a |= ((pairs >> (8 * lane)) & 15) << (4 * lane);
                    w |= ((pairs >> (8 * lane + 4)) & 15) << (4 * lane);
                }}
                std::printf("FAIL a=%04x w=%04x dot=%u expected=%u\\n",
                            a, w, actual, sum + product(pair));
                return 1;
            }}
        }}
    }}
    std::puts("PASS 4294967296 input pairs, all 10 output bits");
}}
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("netlist", type=Path)
    default_lib = Path(os.getenv("SKY130HD", ".")) / "sky130_fd_sc_hd__tt_025C_1v80.lib"
    parser.add_argument("--liberty", type=Path, default=default_lib)
    parser.add_argument("--scratch", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="proof", dir=args.scratch) as tmp:
        folder = Path(tmp)
        netlist = args.netlist.resolve()
        print(f"{netlist} SHA256 {hashlib.sha256(netlist.read_bytes()).hexdigest()}", flush=True)
        module = read_netlist(netlist, args.liberty.resolve(), folder)
        (folder / "check.cpp").write_text(generate(module))
        subprocess.run(["g++", "-std=c++17", "-O3", "-march=native", "check.cpp",
                        "-o", "check"], cwd=folder, check=True)
        return subprocess.run(["./check"], cwd=folder).returncode


if __name__ == "__main__":
    raise SystemExit(main())
