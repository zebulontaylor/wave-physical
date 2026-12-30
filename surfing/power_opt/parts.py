"""Extract series-probe currents while preserving every original ngspice sample."""

from array import array
import math
import re


def project(work, *, independent=False):
    """Return per-rail current in A and leave trace.raw for existing voltage checks."""
    with (work / "parts.raw").open("rb") as source:
        head = bytearray()
        for line in source:
            head.extend(line)
            if line.startswith(b"Variables:"):
                break
        if b"Flags: real" not in head or b"Plotname: Transient Analysis" not in head:
            raise ValueError("wrong ngspice plot")
        width = int(re.search(rb"No. Variables: (\d+)", head)[1])
        count = int(re.search(rb"No. Points: (\d+)", head)[1])
        names, probes, ranges, supply = [], {}, [], None
        for i in range(width):
            idx, name, kind = source.readline().decode("ascii").split()
            if int(idx) != i:
                raise ValueError("incorrect column order")
            match = re.fullmatch(r"i\(vmon_(\w+)\)", name)
            if match:
                if match[1] in probes or kind != "current":
                    raise ValueError(f"bad current {name}")
                probes[match[1]] = i
            else:
                if name == "i(vdd)":
                    supply = i
                names.append(f"\t{len(names)}\t{name}\t{kind}\n")
                if ranges and ranges[-1][1] == i:
                    ranges[-1][1] += 1
                else:
                    ranges.append([i, i + 1])
        if source.readline() != b"Binary:\n" or not probes or count < 2 or supply is None:
            raise ValueError("missing transient or current monitors")
        values = array("d")
        values.fromfile(source, count * width)
        if source.read(1) or not all(map(math.isfinite, values)):
            raise ValueError("invalid binary data")
    with (work / "trace.raw").open("wb") as dest:
        dest.write(re.sub(rb"No. Variables: \d+", f"No. Variables: {len(names)}".encode(), head))
        dest.write("".join(names).encode() + b"Binary:\n")
        for row in range(0, len(values), width):
            if independent:
                if values[row + supply] != 0:
                    raise ValueError("load remains on the common supply")
                values[row + supply] = -math.fsum(values[row + i] for i in probes.values())
            for a, b in ranges:
                dest.write(values[row+a:row+b].tobytes())
    return {k: values[j::width] for k, j in probes.items()}
