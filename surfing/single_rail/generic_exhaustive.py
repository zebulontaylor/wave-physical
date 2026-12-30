"""Prove small combinational BLIF pairs by evaluating the entire AIG miter."""

from pathlib import Path
import re
import subprocess


def _ports(path):
    ports = {}
    for line in path.read_text().splitlines():
        if line.startswith((".inputs ", ".outputs ")):
            kind, *names = line.split()
            if kind in ports or not names or len(set(names)) != len(names):
                raise ValueError(f"invalid {kind} in {path}")
            ports[kind] = names
    if ports.keys() != {".inputs", ".outputs"}:
        raise ValueError(f"missing BLIF ports in {path}")
    return ports


def _miter(out, reference, mapped):
    """Build a single-output mismatch circuit and check its AIGER literals."""
    if any(not re.fullmatch(r"[a-zA-Z0-9_.-]+", name) for name in (reference, mapped)):
        raise ValueError("expected local BLIF filenames")
    ports = _ports(out / reference)
    if ports != _ports(out / mapped):
        raise ValueError("BLIF ports differ")
    for name in ("miter.aig", "miter.aag", "exhaustive.log"):
        (out / name).unlink(missing_ok=True)
    command = f"miter {reference} {mapped}; write_aiger -s miter.aig"
    abc = subprocess.run(["yosys-abc", "-c", command], cwd=out, check=True,
                         capture_output=True, text=True)
    if re.search(r"error|warning|non-driven", abc.stdout + abc.stderr, re.I):
        raise ValueError("ABC failed to build a fully driven miter")
    subprocess.run(["yosys", "-q", "-p", "read_aiger miter.aig; write_aiger -ascii -symbols miter.aag"],
                   cwd=out, check=True)
    with (out / "miter.aag").open() as f:
        tag, *header = f.readline().split()
        nodes, inputs, latches, outputs, gates = map(int, header)
        if (tag != "aag" or inputs != len(ports[".inputs"]) or latches or outputs != 1
                or nodes != inputs + gates):
            raise ValueError("expected a combinational miter with one output")
        for i in range(1, inputs + 1):
            if int(f.readline()) != 2 * i:
                raise ValueError("unexpected AIG input literal")
        trigger = int(f.readline())
        if not 0 <= trigger // 2 <= nodes:
            raise ValueError("invalid AIG output literal")
        pairs = []
        for i in range(inputs + 1, nodes + 1):
            dest, a, b = map(int, f.readline().split())
            if dest != 2 * i or not (0 <= a < dest and 0 <= b < dest):
                raise ValueError("invalid AIG AND gate")
            pairs.append((a, b))
        symbols = [line.split()[1] for line in f if line.startswith("i")]
        if sorted(symbols) != sorted(ports[".inputs"]):
            raise ValueError("miter inputs differ from BLIF")
    return inputs, trigger, pairs


def prove(out: Path, reference: str, mapped: str) -> dict:
    """Prove equivalence for up to 20 input bits in batches of 65,536 assignments."""
    inputs, trigger, pairs = _miter(out, reference, mapped)
    if inputs > 20:
        raise ValueError("exhaustive proof supports at most 20 inputs")
    low = min(inputs, 16)
    mask = (1 << (1 << low)) - 1
    # Each Python integer holds a truth table. Even literals name the
    # positive signal and odd literals name its bitwise complement.
    columns = [0, mask]
    for i in range(low):
        # Alternate 2**i zeros and 2**i ones across the table.
        bit = 1 << (1 << i)
        pattern = mask // (bit + 1) * bit
        columns.extend((pattern, mask ^ pattern))
    for high in range(1 << (inputs - low)):
        values = columns.copy()
        for i in range(inputs - low):
            pattern = mask if high >> i & 1 else 0
            values.extend((pattern, mask ^ pattern))
        for a, b in pairs:
            result = values[a] & values[b]
            values.extend((result, mask ^ result))
        if values[trigger]:
            raise ValueError("exhaustive AIG miter found inequivalent outputs")
    assignments = 1 << inputs
    (out / "exhaustive.log").write_text(f"Equivalent on all {assignments} assignments\n")
    return dict(method="exhaustive AIG miter", inputs=inputs, assignments=assignments,
                and_gates=len(pairs))
