"""Replay measured data and assist pins into the last gate and either receiver."""

from argparse import ArgumentParser
from bisect import bisect_left
from hashlib import sha256
from pathlib import Path
import json
import os
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.io.boundary import BUILD, CORNERS, HERE, SURF, dual_times, edges, measure_changes
from surfing import sweep
from surfing.layout.deck import shared
from surfing.tile.shared import stage
from surfing.tile.trace import payload_sha256, read_raw

OUT = BUILD / "loaded"
INPUTS = HERE / "terminal_inputs.json"
DRIVERS = {474: [464, 466], 475: [467], 483: [465]}
CHECKS = {"tt": (475, 474), "ff": (475, 474), "ss": (483, 474)}
FILES = {
    False: ("cells/dual.spice", "io/io.spice", "io/sense2.spice"),
    True: ("layout/rails.spice", "layout/support.spice", "layout/sense2.spice"),
}


def compress(t, v):
    """Keep linear interpolation within 1 mV at every original sample."""
    keep = {0, len(t) - 1}
    pending = [(0, len(t) - 1)]
    while pending:
        i, j = pending.pop()
        if j <= i + 1:
            continue
        slope = (v[j] - v[i]) / (t[j] - t[i])
        delta, k = max((abs(v[h] - v[i] - slope * (t[h] - t[i])), h) for h in range(i + 1, j))
        if delta > 0.00099:
            keep.add(k)
            pending.extend(((i, k), (k, j)))
    points = [[round(t[i], 5), round(v[i], 7)] for i in sorted(keep)]
    for i, (x, y) in enumerate(zip(t, v, strict=True)):
        j = max(1, min(len(points) - 1, bisect_left(points, [x])))
        (a, b), (c, d) = points[j - 1], points[j]
        if abs(y - b - (d - b) * (x - a) / (c - a)) > 0.001:
            raise ValueError(f"compressed voltage error at {i}")
    return points


def inputs(node):
    return [rail + str(i) for i in DRIVERS[node] for rail in ("t", "n")] + [f"f{node}"]


def reference(words, bit):
    def dot(word):
        return sum(((word >> i) & 15) * ((word >> (i + 16)) & 15) for i in range(0, 16, 4))

    return "".join(str((dot(word) >> bit) & 1) for word in words)


def extract():
    data = {}
    for corner, nodes in CHECKS.items():
        name = "dot4" if corner == "tt" else f"dot4_{corner}"
        dot = json.loads((SURF / f"tile/{name}.json").read_text())
        raw = sweep.BUILD / f"tile/{name}/trace.raw"
        if payload_sha256(raw) != dot["samples_sha256"]:
            raise ValueError("source transient changed")
        t, v = read_raw(raw, dot["source"]["stop_ps"])
        data[corner] = dict(
            source_sha256=dot["samples_sha256"],
            source=dot["source"],
            pins={pin: compress(t, v[pin]) for n in nodes for pin in inputs(n)},
        )
    return data


def stage_corner(corner):
    dest = OUT / corner
    stage(dest, corner)
    for layout, paths in FILES.items():
        lib = "layout" if layout else "schematic"
        content = "\n".join((SURF / p).read_text() for p in paths)
        (dest / f"{lib}.spice").write_text(shared(content) if layout else content)


def deck(corner, node, layout, params, pins):
    c = CORNERS[corner]
    lib = "layout" if layout else "schematic"
    gates = inputs(node)
    body = [
        f"Terminal {corner} {lib} {node}",
        ".option scale=1u klu",
        f".temp {c.temp}",
        ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
        '.include "models.spice"',
        '.include "and.spice"',
        f'.include "{lib}.spice"',
        f"Vdd vdd 0 {c.v}",
        f"Vclear clear 0 PWL(0 {c.v} 100p {c.v} 130p 0)",
    ]
    for pin in gates:
        body.append(f"V{pin} {pin} 0 PWL(")
        body.extend(f"+ {t}p {v}" for t, v in pins[pin])
        body[-1] += ")"
    gate = "sbuf" if len(gates) == 3 else "sxor"
    for label, receiver in (("base", "surf_rx"), ("sense", "surf_rx_sense2")):
        body.extend(
            [
                f"X{label} {' '.join(gates)} {label}t {label}f vdd {gate}",
                f"C{label}t {label}t 0 3f",
                f"C{label}f {label}f 0 3f",
                f"Xrx{label} {label}t {label}f clear {label}q vdd {receiver}",
                f"C{label}q {label}q 0 6f",
                f".save v({label}t) v({label}f) v({label}q)",
            ]
        )
    body.extend(
        [
            ".control",
            "set num_threads=1",
            f"tran {c.step}p {params['stop_ps']}p 0 {c.step}p",
            "write trace.raw all",
            "quit",
            ".endc",
            ".end",
            "",
        ]
    )
    return "\n".join(body)


def measure(t, tr, label, bits, samples, roots, v):
    names = [label + "t", label + "f", label + "q"]
    normalized = {n: [x / v for x in tr[n]] for n in names}
    signals = {}
    for n in names:
        data = normalized[n]
        signals[n[-1]] = dict(
            peak_vdd=round(max(data), 5), rises_ps=[round(a, 3) for a, b in edges(t, data) if b]
        )
    q = normalized[names[-1]]

    def sample(stamp):
        i = bisect_left(t, stamp)
        y = q[i - 1] + (q[i] - q[i - 1]) * (stamp - t[i - 1]) / (t[i] - t[i - 1])
        return "0" if y <= 0.1 else "1" if y >= 0.9 else "x"

    decoded = "".join(sample(r) for r in samples)
    result = dict(signals=signals, sampled=decoded)
    if samples[-1] + 300 < t[-1]:
        result["sampled_plus300"] = "".join(sample(r + 300) for r in samples)
    result["expected_peaks_vdd"] = [
        round(
            max(
                normalized[label + ("t" if bit == "1" else "f")][
                    bisect_left(t, (r + s) / 2) : bisect_left(t, s)
                ]
            ),
            5,
        )
        for r, s, bit in zip(roots, samples, bits, strict=True)
    ]
    try:
        pulses = dual_times(t, normalized, label, bits)
        result["rails"] = [
            dict(rise_ps=round(a - r, 3), width_ps=round(b - a, 3))
            for (a, b), r in zip(pulses, roots, strict=True)
        ]
        if any(
            not (r + s) / 2 < a < s for (a, _), r, s in zip(pulses, roots, samples, strict=True)
        ):
            raise ValueError("output outside its launch window")
        rises = [a for a, _ in pulses]
        changes = measure_changes(t, q, bits, rises)
        changed = [i for i, (a, b) in enumerate(zip(bits, "0" + bits[:-1])) if a != b]
        result["changes"] = [
            dict(
                index=i,
                settle_ps=round(b - rises[i], 3),
                contamination_ps=round(a - rises[i], 3),
                setup_ps=round(samples[i] - b, 3),
            )
            for i, (a, b) in zip(changed, changes, strict=True)
        ]
        if decoded != bits or any(row["setup_ps"] <= 0 for row in result["changes"]):
            raise ValueError("static sample failed")
    except ValueError as exc:
        result["reject"] = str(exc)
    return result


def run(corner, node, layout, params, pins, bits, roots, samples, tag):
    dest = OUT / corner
    text = deck(corner, node, layout, params, pins)
    name = f"{tag}_{'layout' if layout else 'schematic'}"
    source_file, log = [dest / f"{name}.{ext}" for ext in ("sp", "log")]
    raw = dest / "trace.raw"
    raw.unlink(missing_ok=True)
    source_file.write_text(text)
    subprocess.run(
        ["ngspice", "-n", "-b", source_file.name, "-o", log.name],
        cwd=dest,
        check=True,
        stdout=subprocess.DEVNULL,
        env={**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"},
    )
    diagnostics = log.read_text().lower()
    if any(x in diagnostics for x in ("error", "warning", "aborted")):
        raise RuntimeError(f"check {log}")
    t, tr = read_raw(raw, params["stop_ps"])
    result = dict(
        corner=corner,
        layout=layout,
        tag=tag,
        node=node,
        bits=bits,
        roots=roots,
        samples=samples,
        deck_sha256=sha256(text.encode()).hexdigest(),
    )
    for label in ("base", "sense"):
        result[label] = measure(t, tr, label, bits, samples, roots, CORNERS[corner].v)
    print(
        corner,
        name,
        bits,
        *(result[k].get("reject", "pass") for k in ("base", "sense")),
        flush=True,
    )
    (dest / f"{name}.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    return result


def cases():
    sources = json.loads(INPUTS.read_text())
    for corner, nodes in CHECKS.items():
        label = "dot4" if corner == "tt" else f"dot4_{corner}"
        dot = json.loads((SURF / f"tile/{label}.json").read_text())
        source = sources[corner]
        if source["source_sha256"] != dot["samples_sha256"] or source["source"] != dot["source"]:
            raise ValueError("dot4 source mismatch")
        stimulus = dot["source"]
        period = stimulus["period_ps"]
        roots = [stimulus["rise_ps"] + i * period for i in range(len(stimulus["words"]))]
        samples = [r + 2 * period for r in roots]
        for node in nodes:
            bit = dot["pins"]["outputs"].index([f"t{node}", f"n{node}"])
            bits = reference(stimulus["words"], bit)
            for layout in (False, True):
                yield (
                    corner,
                    node,
                    layout,
                    stimulus,
                    source["pins"],
                    bits,
                    roots,
                    samples,
                    f"dot_{node}",
                )


def hashes():
    paths = (
        "and.spice",
        "models.sha256",
        "sweep.py",
        "io/loaded.py",
        "io/terminal_inputs.json",
        "io/boundary.py",
        "layout/deck.py",
        "tile/shared.py",
        "tile/trace.py",
        *FILES[False],
        *FILES[True],
    )
    return {p: sha256((SURF / p).read_bytes()).hexdigest() for p in paths}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument(
        "--extract", action="store_true", help="check samples against dot4 transients"
    )
    args = parser.parse_args()
    if args.extract and extract() != json.loads(INPUTS.read_text()):
        raise ValueError("terminal replay mismatch")
    prepare()
    report([run(*case) for case in cases()])


def prepare():
    sweep.fetch_models()
    for c in CHECKS:
        stage_corner(c)


def report(rows, filename="loaded.json", extras=None):
    version = subprocess.check_output(["ngspice", "-v"], text=True)
    data = dict(
        source_sha256=hashes() | (extras or {}),
        revision=sweep.REV,
        ngspice=next(s.split()[1] for s in version.splitlines() if "ngspice-" in s),
        trials=rows,
    )
    path = OUT / filename
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    print(path)


if __name__ == "__main__":
    main()
