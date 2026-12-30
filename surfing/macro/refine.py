"""Repeat the four eight-stage threshold controls at a 2 ps maximum timestep."""

import argparse
from bisect import bisect_left, bisect_right
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from surfing.arithmetic import add2
from surfing.macro import run

DEST = run.BUILD/"eight"


def electrical(text):
    """Exclude the title, output selection and time resolution only."""
    return "\n".join(s for s in text.splitlines()[1:] if not s.startswith((".save", ".tran")))


def fine_deck(macro, body, names, args, controls):
    original, stop, monitor = run.netlist(macro, body, names, args, **controls)
    if (DEST/(args["name"]+".sp")).read_text() != original:
        raise ValueError(f"Stale reference deck {args['name']}")
    fine = dict(args, step=2, name=args["name"]+"_2ps")
    text, end, _ = run.netlist(macro, body, names, fine, **controls)
    probes = [f"v({node})" for node in sorted(macro.terminals)]
    lines = []
    for line in text.splitlines():
        if line.startswith(".save"):
            continue
        if line == ".control":
            lines.extend(".save "+" ".join(probes[i:i+20]) for i in range(0, len(probes), 20))
        lines.append(line)
    text = "\n".join(lines)+"\n"
    if stop != end or electrical(text) != electrical(original):
        raise ValueError("Changed circuit or stimulus")
    return fine, (text, end, monitor)


def brackets(time, voltage, level):
    """Keep the two sample times around each input and output rise."""
    return {pin: [(time[i-1], time[i]) for i in range(1, len(time)) if v[i-1] < level <= v[i]]
            for pin, v in voltage.items()}


def spread_interval(left, right, bank):
    """Range of maximum rise separation if each edge is anywhere in its sample interval."""
    low, high = [], []
    for node in bank:
        for pin in add2.rails(node):
            for (a, b), (c, d) in zip(left[pin], right[pin], strict=True):
                low.append(max(0, c-b, a-d))
                high.append(max(d-a, b-c))
    return [round(max(low), 4), round(max(high), 4)]


def diagnose(trace, time, voltage):
    """Check polarity, causal order and storage separately from the 90% pulse test."""
    args = trace["deck_args"]
    vdd = add2.PVT[args["corner"]][0]
    roots = [500+i*args["period"] for i in range(len(args["words"]))]
    words = [add2.expected(w, args["links"]) for w in args["words"]]
    clocks = ["clk"]+trace["pins"]["taps"]
    pulses, weak = {}, []
    for node in clocks+list(words[0]):
        group = [node] if node in clocks else add2.rails(node)
        pulses[node] = add2.events(trace, group)
        for i, ((start, end, rail), word) in enumerate(zip(pulses[node], words, strict=True)):
            if rail != (node if node in clocks else group[1-word[node]]):
                raise ValueError(f"Incorrect rail at {node} launch {i}")
            if i and start <= pulses[node][i-1][1]:
                raise ValueError(f"Overlapping pulses at {node} launch {i}")
            peak = max(voltage[rail][bisect_left(time, start):bisect_right(time, end)])
            if peak < .9*vdd:
                weak.append(dict(rail=rail, launch=i, peak_v=round(peak, 6)))
    add2.check_order(args, roots, words, clocks, pulses)
    outputs = add2.vectors(trace)["outputs"]
    storage = add2.receiver(trace, time, voltage, roots, outputs, vdd)
    try:
        add2.measure(trace, time, voltage)
        passed, reason = True, None
    except ValueError as error:
        if not weak or "runt at launch" not in str(error):
            raise
        passed, reason = False, str(error)
    # A common time range shows the driving relay, its successor and the local tap.
    sel = slice(bisect_left(time, 1200), bisect_right(time, 2000))
    wave = {pin: [round(x, 6) for x in voltage[pin][sel]] for pin in ("r3_2t", "r4_2t", "f6")}
    wave["time_ps"] = [round(x, 5) for x in time[sel]]
    return dict(metal_passed=passed, reason=reason, weak=weak, q=storage,
                output_words=[x["word"] for x in outputs], first_relay_pulse=wave)


def measure(macro, args, controls, net, saved, reference=None):
    time, all_volts = run.simulate(args, net, DEST, saved)
    voltage = {pin: all_volts[pin] for pin in macro.terminals}
    trace = add2.trace(args, time, voltage)
    trace.update(controls=controls, deck_sha256=sha256(net[0].encode()).hexdigest())
    name = args["name"]
    path = DEST/"traces"/(name+".json")
    if reference is not None:
        if json.loads(path.read_text()) != trace:
            raise ValueError(f"Stale reference trace {name}")
    else:
        if set(all_volts) != set(macro.terminals):
            raise ValueError("Wrong probe set")
        add2.write_json(path, trace)
    summary = diagnose(trace, time, voltage)
    summary.update(name=name, step_ps=args["step"], deck_sha256=trace["deck_sha256"],
                   trace_sha256=run.extract.build.digest(path),
                   electrical_sha256=sha256(electrical(net[0]).encode()).hexdigest(),
                   samples_sha256=run.payload_sha256(DEST/(name+".raw")))
    if reference is not None:
        for key in ("deck_sha256", "trace_sha256", "samples_sha256"):
            if summary[key] != reference[key]:
                raise ValueError(f"Reference {name} differs at {key}")
        if summary["metal_passed"] != reference["passed"]:
            raise ValueError(f"Reference checks disagree on {name}")
    print(name, summary["reason"] or "metal probes pass", flush=True)
    return summary, trace, brackets(time, voltage, .5*add2.PVT[args["corner"]][0])


def compare(measured):
    """Compare matched rises even for controls that fail the amplitude check."""
    (a, early, left), (b, late, right) = measured
    return dict(metal_passed=a["metal_passed"] and b["metal_passed"],
                stage_spread_ps=run.contrast(early, late),
                stage_relative_spread_ps=run.contrast(early, late, relative=True),
                tx_sample_interval_ps=spread_interval(left, right, add2.INPUTS),
                output_sample_interval_ps=spread_interval(left, right, add2.OUTPUTS))


def waveform(result):
    """Plot the measured relay pulse for the faster of the two transmitter settings."""
    values = {row["name"]: row["first_relay_pulse"] for row in result["runs"]}
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" role="img" viewBox="0 0 960 500" width="960" height="500">',
           '<title>Relay output with and without timing assistance</title>',
           '<desc>At the first 3 + 1 launch, only the assisted relay reaches 90% of its supply.</desc>',
           '<rect width="960" height="500" fill="white"/>',
           '<g font-family="DejaVu Sans, sans-serif" fill="#193449" font-size="16">',
           '<text x="32" y="36" font-size="25" font-weight="700">Relay output with and without timing assistance</text>',
           '<text x="32" y="65">r4_2t   ·   First 3 + 1 launch   ·   Faster transmitters   ·   TT, 1.80 V, 25 °C   ·   2 ps maximum step</text>']

    def x(ps):
        return 92+1.02*(ps-700)

    def y(v):
        return 400-140*v

    for ps in range(700, 1501, 100):
        svg.append(f'<path stroke="#e2eaf0" d="M{x(ps):g} 120V425"/>')
        svg.append(f'<text x="{x(ps):g}" y="447" text-anchor="middle">{ps}</text>')
    for v in (0, .45, .9, 1.35, 1.8):
        svg.append(f'<path stroke="#cbd6df" d="M92 {y(v):g}H908"/>')
        svg.append(f'<text x="79" y="{y(v)+5:g}" text-anchor="end">{v:.2f}</text>')
    svg.extend(['<text x="500" y="481" text-anchor="middle">Time after the first root rise (ps)</text>',
                '<text transform="translate(23 272) rotate(-90)" text-anchor="middle">Voltage (V)</text>',
                f'<path stroke="#536476" stroke-dasharray="6 5" stroke-width="2" d="M92 {y(1.62):g}H908"/>',
                f'<text x="103" y="{y(1.62)-7:g}">1.62 V requirement</text>'])
    for mode, color, dx in (("on", "#006e68", 93), ("off", "#ac411c", 460)):
        data = values[f"eight_{mode}_early_2ps"]
        pts = " ".join(f"{x(t-500):.2f},{y(v):.2f}"
                       for t, v in zip(data["time_ps"], data["r4_2t"], strict=True))
        label = f"Assist {mode}   ·   {max(data['r4_2t']):.3f} V peak"
        svg.extend([f'<path stroke="{color}" stroke-width="4" d="M{dx} 97h36"/>',
                    f'<text x="{dx+46}" y="102" fill="{color}" font-weight="700">{label}</text>',
                    f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="3"/>'])
    return "\n".join([*svg, "</g>", "</svg>", ""])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--remeasure", action="store_true", help="use the saved 2 ps runs")
    options = parser.parse_args()
    run.sweep.fetch_models()
    macro = run.Adder(links=5)
    body, geometry, names = run.extract.geometry(macro, DEST, True)
    baseline = json.loads((DEST/"results.json").read_text())
    if baseline["geometry"] != geometry:
        raise ValueError("Layout differs from reference")
    rows = {r["name"]: r for r in baseline["runs"]}
    models = run.extract.build.digest(DEST/"tt/models.spice")
    data, runs = {}, []
    for args, controls in run.trials(True):
        if not controls["shift_mv"]:
            continue
        reference = rows[args["name"]]
        if models != reference["models_sha256"]:
            raise ValueError("TT models differ from reference")
        default = run.netlist(macro, body, names, args, **controls)
        fine, net = fine_deck(macro, body, names, args, controls)
        for params, circuit, saved, row in ((args, default, True, reference),
                                            (fine, net, options.remeasure, None)):
            group = ("on" if controls["assisted"] else "off")+"_"+str(params["step"])+"ps"
            result = measure(macro, params, controls, circuit, saved, row)
            data.setdefault(group, []).append(result)
            runs.append(result[0])
    result = dict(ngspice=baseline["versions"]["ngspice"], models_sha256=models,
                  source_sha256=run.extract.build.digest(Path(__file__)),
                  reference_sha256=run.extract.build.digest(DEST/"results.json"),
                  pairs={key: compare(pair) for key, pair in data.items()}, runs=runs)
    add2.write_json(DEST/"resolution.json", result)
    (DEST/"relay.svg").write_text(waveform(result))


if __name__ == "__main__":
    main()
