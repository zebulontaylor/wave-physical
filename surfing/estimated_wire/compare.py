"""Score a frozen set of SPICE runs against the matching coupled transients."""

import argparse
import json
import re
from hashlib import sha256
from pathlib import Path

from surfing.compact.design import circuit
from surfing.compact_rc.deck import BUILD, design
from surfing.compact_rc.dot import dot_design, measure
from surfing.extracted.check import gate_inputs, reads
from surfing.tile.measure import check_q, expected
from surfing.tile.run import graph as reference
from surfing.tile.run import rail
from surfing.tile.trace import edges, events, read_raw

from .run import HERE, MODES, PERIODS, TRIAL, WORK, prepare, signature

ACTUAL = HERE.parent / "compact_rc/evidence"


def checked_result(d, folder, summary):
    row = measure(d, folder)
    if json.loads(json.dumps(row)) != json.loads(summary.read_bytes()):
        raise ValueError(f"raw samples differ from {summary}")
    return row


def extract(d, folder):
    """Keep rising and falling 50% crossings in fs from the associated root."""
    src, graph = d["source"], d["graph"]
    t, v = read_raw(folder / "trace.raw", src["stop_ps"])
    traces = {p: edges(t, wave, d["supply_v"] / 2) for p, wave in v.items()}
    roots = traces["clk"]["rise_ps"]
    truth = [expected(graph, w) for w in src["words"]]
    direct = d["annotation"].get("ideal")
    if roots != [src["rise_ps"] + j * src["period_ps"] for j in range(len(truth))]:
        raise ValueError("unexpected launch roots")

    def pair(pin, names):
        try:
            pulses = events(names, traces)
        except ValueError:
            return None
        if [p[2] for p in pulses] != [row[pin] for row in truth]:
            return None
        return [
            [round(1000 * (a - r)), round(1000 * (a + w - r))]
            for (a, w, _), r in zip(pulses, roots, strict=True)
        ]

    def timing(name):
        trace = traces[name]
        if len(trace["rise_ps"]) != len(roots) or len(trace["fall_ps"]) != len(roots):
            return None
        return [
            [round(1000 * (a - r)), round(1000 * (b - r))]
            for a, b, r in zip(trace["rise_ps"], trace["fall_ps"], roots, strict=True)
        ]

    fast = {pin: timing(pin) for bank in d["pins"]["leaves"] for pin in bank}
    taps = {pin: timing(pin) for bank in d["pins"]["spines"] for pin in bank}
    tx = {str(i): pair(i, rail(i)) for i in graph["inputs"]}
    gates, sink, rx = {}, {}, {}
    for gate in graph["nodes"]:
        i = gate["id"]
        gates[str(i)] = pair(i, rail(i))
        for k, (src_id, pins) in enumerate(gate_inputs(gate)):
            sink[f"{i}.{k}"] = pair(src_id, rail(src_id) if direct else pins)
    for k, i in enumerate(graph["outputs"]):
        terminals = [f"pin_xrx{k}_{p}" for p in ("one", "zero")]
        rx[str(i)] = pair(i, rail(i) if direct else terminals)
    return dict(tx=tx, gates=gates, logic_inputs=sink, receivers=rx, assist=fast, taps=taps)


def test_reads(d, folder, points):
    """Test each predicted guarded read and its two guard points on coupled SPICE."""
    src, vdd = d["source"], d["supply_v"]
    t, v = read_raw(folder / "trace.raw", src["stop_ps"])
    outputs = [[f"pin_xrx{i}_one", f"pin_xrx{i}_zero"] for i in range(len(d["pins"]["q"]))]
    probes = ["clk", *d["pins"]["q"], *(p for pair in outputs for p in pair)]
    traces = {p: edges(t, v[p], vdd / 2) for p in probes}
    target = [reference.reference(d["name"], word) for word in src["words"]]
    pins = dict(d["pins"], outputs=outputs)
    tested = {}
    for center in sorted(points):
        failures = []
        bad = []
        for shift in (-20, 0, 20):
            stamps = [root + center + shift for root in traces["clk"]["rise_ps"]]
            samples = reads(t, v, pins["q"], stamps, target, vdd)
            bad.append(sum(row["bad_bits"] for row in samples))
            try:
                check_q(t, v, traces, pins, target, stamps, vdd)
            except (ValueError, IndexError) as err:
                failures.append([shift, str(err)])
        tested[center] = dict(delay_ps=center, bad_bits=bad, failures=failures)
    return tested


def collect(period, work, forecast, *, trial=TRIAL, modes=MODES, actual_dir=None):
    actual = f"tight{period}_coupled"
    data = {}
    assigned = None
    for model in (*modes, "coupled"):
        if model == "coupled":
            d = dot_design(trial, period, 70, (), coupled=True)
            folder, summary = BUILD / actual, ACTUAL / f"{actual}.json"
            if actual_dir:
                folder, summary = actual_dir, actual_dir / "results.json"
        else:
            key = f"{model}{period}"
            d = prepare(model, period, trial)
            folder, summary = work / key, work / key / "results.json"
            if sha256(d["deck"].encode()).hexdigest() != forecast["runs"][key]["deck_sha256"]:
                raise ValueError(f"forecast changed at {key}")
        result = checked_result(d, folder, summary)
        # Stimuli, transistor includes, intentional padding and receiver loads
        # are common. Only connections to interconnect elements may differ.
        devices = []
        instances = []
        for line in d["deck"].splitlines():
            fields = line.split()
            if line.startswith(("Cpad", "Cq", "X")):
                devices.append([fields[0], fields[-1]])
                instances.append(fields)
            elif line.startswith("V"):
                devices.append(fields)
        common = signature(
            [
                devices,
                result["includes_sha256"],
                result["source"],
                result["step_ps"],
                result["annotation"]["graph_sha256"],
            ]
        )
        if data and common != data[modes[0]]["fixture_sha256"]:
            raise ValueError(f"unmatched stimulus, graph, device or external load in {model}")
        if model != "tiny":
            if assigned is not None and assigned != instances:
                raise ValueError(f"changed signal terminal in {model}")
            assigned = instances
        fields = (
            "source",
            "deck_sha256",
            "samples_sha256",
            "ngspice",
            "verdict",
            "errors",
            "common_q_bands_ps",
            "guarded_read_ps",
            "quality",
            "energy_per_launch_pj",
        )
        record = {k: result[k] for k in fields}
        record["fixture_sha256"] = common
        record["d_guard_ps"] = [result["launch"][k] for k in ("min_setup_ps", "min_hold_ps")]
        record["edges_fs"] = extract(d, folder)
        data[model] = record
    trials = test_reads(d, folder, {p for m in modes for p in data[m]["guarded_read_ps"]})
    for model in modes:
        data[model]["coupled_q_reads"] = [trials[p] for p in data[model]["guarded_read_ps"]]
    return data


def enabled(gate, pulses, bits):
    """A false AND can fire on the first low. Majority takes two agreeing pins."""
    op = gate["op"]
    if op == "sand" and not all(bits):
        pulses = [min(p for p, b in zip(pulses, bits, strict=True) if not b)]
    if op == "smaj":
        matching = [p for p, b in zip(pulses, bits, strict=True) if b == (sum(bits) >= 2)]
        pulses = sorted(matching)[:2]
    return max(p[0] for p in pulses), min(p[1] for p in pulses)


def metrics(record, graph):
    edges = record["edges_fs"]
    src = record["source"]
    truth = [expected(graph, w) for w in src["words"]]
    out = {}
    for family, group in edges.items():
        for pin, rows in group.items():
            if rows is None:
                continue
            for j, (a, b) in enumerate(rows):
                key = (pin, j)
                out.setdefault(family + "_rise", {})[key] = a
                out.setdefault(family + "_width", {})[key] = b - a
                if j:
                    out.setdefault(family + "_gap", {})[key] = (
                        a + src["period_ps"] * 1000 - rows[j - 1][1]
                    )
    for g in graph["nodes"]:
        i = g["id"]
        fast = edges["assist"][f"f{i}"]
        args = [edges["logic_inputs"][f"{i}.{k}"] for k in range(len(g["args"]))]
        if not fast or not all(args):
            continue
        for j, (a, b) in enumerate(fast):
            on, off = enabled(g, [arg[j] for arg in args], [truth[j][p] for p in g["args"]])
            out.setdefault("assist_overlap", {})[(str(i), j)] = min(off, b) - max(on, a)
            out.setdefault("enable_minus_assist", {})[(str(i), j)] = on - a
    return out


def error(actual, predicted):
    """Use corresponding pins and launches. No phase alignment or cherry-picked edges."""
    pairs = actual.keys() & predicted.keys()
    if not pairs:
        return None
    delta = {p: predicted[p] - actual[p] for p in sorted(pairs)}
    key = max(delta, key=lambda k: abs(delta[k]))
    return dict(
        paired=len(pairs),
        bias_ps=round(sum(delta.values()) / len(pairs) / 1000, 3),
        mae_ps=round(sum(map(abs, delta.values())) / len(pairs) / 1000, 3),
        worst=dict(
            pin=key[0],
            launch=key[1],
            actual_ps=actual[key] / 1000,
            forecast_ps=predicted[key] / 1000,
            delta_ps=delta[key] / 1000,
        ),
    )


def score(data, graph):
    actual = metrics(data["coupled"], graph)
    reference = data["coupled"]["common_q_bands_ps"]
    result = {}
    for model, row in data.items():
        points = metrics(row, graph)
        intervals = row["common_q_bands_ps"]
        failures = {
            key: [pin for pin, pulses in group.items() if pulses is None]
            for key, group in row["edges_fs"].items()
        }
        minimum = {key: min(values.values()) / 1000 for key, values in points.items()}
        record = dict(
            q_ps=intervals,
            guarded_read_ps=row["guarded_read_ps"],
            verdict=row["verdict"],
            errors=row["errors"],
            invalid_pairs={k: v for k, v in failures.items() if v},
            min_ps=minimum,
            d_guard_ps=row["d_guard_ps"],
            sample_sha256=row["samples_sha256"],
        )
        if model != "coupled":
            record["coupled_q_reads"] = row["coupled_q_reads"]
            record["residuals"] = {k: error(values, points.get(k, {})) for k, values in actual.items()}
            if len(intervals) == len(reference) == 1:
                record["q_error_ps"] = [
                    round(p - a, 3) for p, a in zip(intervals[0], reference[0], strict=True)
                ]
                record["guarded_on_actual_ps"] = [
                    trial["delay_ps"]
                    for trial in row["coupled_q_reads"]
                    if not any(trial["bad_bits"])
                    and not trial["failures"]
                    and reference[0][0] + 20 <= trial["delay_ps"] <= reference[0][1] - 20
                ]
        result[model] = record
    return result


def assignment(deck):
    pairs = re.findall(r"^Rp\w+ (\w+) (f\d+) ", deck, re.M)
    if len(pairs) != 274 or len({p for _, p in pairs}) != 274:
        raise ValueError("incomplete assist mapping")
    return {p: d for d, p in pairs}


def compare_seed():
    old = assignment((BUILD / "tight720_seed/run.sp").read_text())
    current = assignment(prepare("tiny", 720)["deck"])
    graph = json.loads((TRIAL / "graph.json").read_bytes())
    if any(graph["branches"][pin][0] != driver for pin, driver in current.items()):
        raise ValueError("nominal wire model changed timing assignment")
    changed = sorted(pin for pin, driver in current.items() if old[pin] != driver)
    return dict(
        changed=len(changed),
        tx_changed=sum(int(p[1:]) < 64 for p in changed),
        terminals=len(current),
        original_sha256=signature(old),
        assigned_sha256=signature(current),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, default=WORK)
    parser.add_argument("--save", action="store_true")
    parser.add_argument("--samples", action="store_true", help="remeasure all SPICE waveforms")
    args = parser.parse_args()
    forecast = json.loads((HERE / "forecast.json").read_bytes())
    raw = args.save or args.samples
    graph = design(TRIAL)[0]["graph"] if raw else circuit("cut2", 480, name="dot4")["graph"]
    archive = HERE / "results.json"
    seed = compare_seed() if raw else json.loads(archive.read_bytes())["seed"]
    summary = dict(seed=seed, trials={})
    for period in PERIODS:
        path = HERE / f"edges{period}.json"
        if raw:
            data = collect(period, args.work, forecast)
            if args.save:
                path.write_text(json.dumps(data, separators=(",", ":"), allow_nan=False) + "\n")
            elif data != json.loads(path.read_bytes()):
                raise ValueError(f"sample drift at {period}")
        else:
            data = json.loads(path.read_bytes())
        for model in MODES:
            if data[model]["deck_sha256"] != forecast["runs"][f"{model}{period}"]["deck_sha256"]:
                raise ValueError("unexpected forecast deck")
        result = score(data, graph)
        summary["trials"][str(period)] = result
        print(period, {k: v["q_ps"] for k, v in result.items()})
    if args.save:
        archive.write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n")
    elif summary != json.loads(archive.read_bytes()):
        raise ValueError("score differs from archive")


if __name__ == "__main__":
    main()
