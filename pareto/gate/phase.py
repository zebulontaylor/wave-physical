"""Apply a separately labelled ideal clock offset to a copy of the propagation SDF."""

import re

from gate import launch
from gate.check import clock_insertions
from preflight import require


def shifted(sdf, info, phase_ps):
    """Shift both polarities at the leaf wires, leaving the routed data delays untouched."""
    outer = info["launches"] + info["captures"]
    if info.get("depth", {}).get("phase_bank") == "middle":
        require(info["top"] == "tiledcompact_pipe" and info["middles"] and phase_ps != 0,
                "midpoint shift requires a registered cut")
        # For an earlier midpoint, delay both outside banks equally so all SDF delays stay positive.
        selected = set(info["middles"] if phase_ps > 0 else outer)
    else:
        require(info["top"] == "tiledcompact_wave" and phase_ps != 0, "phase experiment requires a wave")
        selected = set(info["captures" if phase_ps > 0 else "launches"])
    offset = abs(phase_ps) * 1000
    seen = set()

    def wire(match):
        name = match[2]
        if name not in selected:
            return match[0]
        require(name not in seen, f"duplicate clock wire at {name}")
        seen.add(name)
        shifted_values = []
        for group in (match[3], match[4]):
            fields = []
            for number in group.split(":"):
                require(re.fullmatch(r"\d+\.\d{6}", number), "expected fs clock increments")
                value = int(number.replace(".", "")) + offset
                fields.append(f"{value // 1000000}.{value % 1000000:06d}")
            require(len(fields) == 3, "expected full clock delay triplets")
            shifted_values.append("(" + ":".join(fields) + ")")
        return match[1] + " ".join(shifted_values) + ")"

    # Match only the two-triplet CLK leaf wire emitted by OpenSTA.
    pattern = r"(\(INTERCONNECT \S+ (\w+)/CLK )\(([^()]+)\) \(([^()]+)\)\)"
    output = re.sub(pattern, wire, sdf)
    require(seen == selected, "missing clock leaf")
    names = outer + info.get("middles", [])
    actual = clock_insertions(output, names)
    base = clock_insertions(sdf, names)
    require(all(actual[n] == base[n] + (offset if n in selected else 0) for n in names),
            "clock offset differs from requested shift")
    return output


def aperture(source, tag, period_ps, info, sdf):
    """The drive event follows one nominated rising clock by exactly half a period."""
    checks, _, capture, uncertainty, coverage = launch.load(source, tag)
    clocks = clock_insertions(sdf, info["launches"] + [capture])
    anchor = info["launches"][0] if info["depth"].get("drive_launch") else capture
    report = launch.margins(checks, clocks, anchor, period_ps // 2 * 2, uncertainty, 0, 0)
    # With no source errors, each slack grows by exactly half the period increment.
    if period_ps % 2:
        # Both extrema can refer to the same pin and polarity.
        report["worst"] = {side: row.copy() for side, row in report["worst"].items()}
        for row in report["worst"].values():
            for side in ("setup", "hold"):
                row[side + "_slack_fs"] += 500
        report["period_ps"] = period_ps
        report["passed"] = all(row[k + "_slack_fs"] > 0 for k, row in report["worst"].items())
    return dict(report, corner=tag, anchor=anchor, raw_sdf_sha256=coverage["raw_sdf_sha256"],
                sdf_sha256=info["annotation"][tag]["sdf_sha256"])
