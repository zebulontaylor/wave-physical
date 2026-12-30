"""Run unseen operand vectors at a fixed tile period, data phase and read delay."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from surfing.compact_rc.dot import BUILD, HERE, ROUTE, dot_design, measure, simulate, stage
from surfing.extracted.check import reads
from surfing.tile.measure import check_q, expected, graph
from surfing.tile.run import stimuli
from surfing.tile.trace import edges, read_raw
from patterns import analog, directed


# Greedy witnesses for the remaining input tuples of the fused gates.
# Each step selected the largest unsigned word among equal best gains
# in patterns._candidates("tile"). The gains were 26, 16, 10, 8, 6, 4, 2.
COMPLEMENT = [
    0xFFF5FD5B7B7FEFDF, 0xFFFFFF57FFBF7FFF, 0xFF76FFF58FAC76A9,
    0xDF7FFAFFEFFF7FFF, 0xFFF3F7F7FFF5FF77, 0xFFDDFB99BF7F753F,
    0xFFFFCBEFFCFD773F,
]
# Change one column operand while all row operands stay zero. Gate 331
# must emit three false pulses, including two successive internal resets.
ZERO_PRODUCTS = [1 << bit for bit in (61, 62, 63)]


def patterns_at_gates(g, words):
    """Count ideal input tuples separately at each physical arithmetic gate."""
    truth = [expected(g, word) for word in words]
    seen = maximum = complete = 0
    for gate in g["nodes"]:
        patterns = {tuple(row[i] for i in gate["args"]) for row in truth}
        size = 1 << len(gate["args"])
        maximum += size
        seen += len(patterns)
        complete += len(patterns) == size
    return dict(distinct=seen, possible=maximum, complete_gates=complete, gates=len(g["nodes"]))


def replace_vectors(d, mode):
    """Change only the clock and D waveforms and the total transient duration."""
    src = d["source"]
    base = analog("tile")
    if d["name"] != "tile" or src["words"] != base+[base[-1]] or "tx_bits" not in d:
        raise ValueError("expected a six-wave local tile baseline")
    words = directed("tile")
    if words[:len(base)] != base or len(set(words)) != len(words):
        raise ValueError("directed test no longer begins with the original five words")
    if mode == "heldout":
        words = words[len(base):len(base)+6]
        if len(words) != 6 or set(words) & set(base):
            raise ValueError("need six distinct new words")
    elif mode in ("complement", "extended"):
        if set(words) & set(COMPLEMENT + ZERO_PRODUCTS):
            raise ValueError("complement duplicates a directed word")
        coverage = patterns_at_gates(d["graph"], words + COMPLEMENT)
        if coverage["distinct"] != coverage["possible"]:
            raise ValueError("missing local input tuple")
        words = COMPLEMENT.copy()
        if mode == "extended":
            words.extend(ZERO_PRODUCTS)
    elif mode != "directed":
        raise ValueError("unknown vector set")
    return submit(d, words, mode)


def submit(d, words, mode="probe"):
    """Drive a prepared local tile with a custom sequence at its original phase."""
    words = list(words)
    src = d["source"]
    if len(words) < 2 or any(type(word) is not int or not 0 <= word < 2**64 for word in words):
        raise ValueError("expected at least two unsigned 64-bit input words")
    if d["name"] != "tile" or "tx_bits" not in d:
        raise ValueError("expected an unmodified local tile")
    period, step = src["period_ps"], d["step_ps"]

    def waveforms(data):
        roots = [src["rise_ps"]+j*period for j in range(len(data))]
        starts = [root+d["data_offset_ps"]+period//5 for root in roots]
        clk = stimuli([], data, roots, period, d["supply_v"])
        pins = stimuli(range(64), data, starts, period, d["supply_v"])[2:]
        return "\n".join(clk + pins)+"\n"

    def tran(stop):
        return f".tran {step}p {stop}p 0 {step}p"

    old, stop = waveforms(src["words"]), src["stop_ps"]
    text = d["deck"]
    if text.count(old) != 1 or text.count(tran(stop)) != 1:
        raise ValueError("unexpected stimulus or transient")
    total = stop + period*(len(words)-len(src["words"]))
    text = text.replace(old, waveforms(words)).replace(tran(stop), tran(total))
    annotation = dict(d["annotation"], vectors=mode)
    annotation["base_ideal_deck_sha256"] = annotation.pop("ideal_deck_sha256")
    return dict(d, annotation=annotation, source=dict(src, words=words, stop_ps=total), deck=text)


def qualified(result, reference, center):
    """Accept either a scanned read or a matching independent phase check."""
    if result["verdict"] != "pass":
        return False
    if center in result["guarded_read_ps"]:
        return True
    source = HERE / "evidence" / (reference.removesuffix("_coupled")+"_phase.json")
    if not source.exists():
        return False
    for row in json.loads(source.read_text()):
        if row["case"] != reference or row["samples_sha256"] != result["samples_sha256"]:
            continue
        for probe in row["probes"]:
            if (probe["inside"] and probe["center_ps"] == center and
                    probe["trials"] == [dict(delay_ps=t, bad_bits=0)
                                        for t in (center-20, center, center+20)]):
                return True
    return False


def design(reference, center, mode):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", reference):
        raise ValueError("expected the name of an archived reference")
    result = json.loads((HERE/f"evidence/{reference}.json").read_text())
    if not qualified(result, reference, center):
        raise ValueError("use a passing period and its guarded read delay")
    route = ROUTE.parent/result["annotation"]["route"]
    d = dot_design(route, result["source"]["period_ps"], result["data_offset_ps"],
                   (), coupled=True, corner=result["corner"])
    if sha256(d["deck"].encode()).hexdigest() != result["deck_sha256"]:
        raise ValueError("reference deck has changed")
    for name, text in d["cell_files"].items():
        if sha256(text.encode()).hexdigest() != result["includes_sha256"][name]:
            raise ValueError(f"changed reference library {name}")
    return replace_vectors(d, mode)


def capture(result, time, values, reference, center):
    """Check the required read and its two guards, independent of the phase search."""
    src, vdd = result["source"], result["supply_v"]
    roots = [src["rise_ps"]+i*src["period_ps"] for i in range(len(src["words"]))]
    expected = [graph.reference("tile", w) for w in src["words"]]
    rx = [[f"pin_xrx{i}_one", f"pin_xrx{i}_zero"] for i in range(40)]
    pins = dict(q=[f"q{i}" for i in range(40)], outputs=rx)
    traces = {p: edges(time, values[p], .5*vdd) for p in
              [*pins["q"], *(p for pair in rx for p in pair)]}
    trials = []
    for delay in (center-20, center, center+20):
        stamps = [r+delay for r in roots]
        observed = reads(time, values, pins["q"], stamps, expected, vdd)
        row = dict(delay_ps=delay, bad_bits=sum(t["bad_bits"] for t in observed))
        try:
            check_q(time, values, traces, pins, expected, stamps, vdd)
        except (IndexError, ValueError) as error:
            row["failure"] = str(error)
        trials.append(row)
    inside = any(a <= center-20 and center+20 <= b for a,b in result["common_q_bands_ps"])
    return dict(reference=reference, center_ps=center, trials=trials,
                bits_per_trial=len(roots)*len(pins["q"]), inside=inside)


def check(d, dest, reference, center):
    result = measure(d, dest)
    # This diagnostic assumes the first two words set every input low then high.
    if d["annotation"]["vectors"] != "directed":
        result.pop("tx_peaks")
    result["vector_patterns"] = patterns_at_gates(d["graph"], d["source"]["words"])
    time, values = read_raw(dest/"trace.raw", d["source"]["stop_ps"])
    fixed = capture(result, time, values, reference, center)
    if not fixed["inside"] or any(r["bad_bits"] or "failure" in r for r in fixed["trials"]):
        result["errors"]["fixed_read"] = 1
        result["verdict"] = "fail"
    result["fixed_capture"] = fixed
    return result


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("--reference", required=True)
    parser.add_argument("--center", type=int, required=True)
    parser.add_argument("--mode", choices=("heldout", "directed", "complement", "extended"),
                        default="heldout")
    parser.add_argument("--scratch", type=Path, default=BUILD)
    parser.add_argument("--measure-only", action="store_true")
    parser.add_argument("--archive", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.name) or args.name == args.reference:
        parser.error("choose a new case name")
    d = design(args.reference, args.center, args.mode)
    dest = args.scratch / args.name
    if not args.measure_only:
        stage(d, dest)
        print(dest, d["source"], flush=True)
        simulate(dest)
    result = check(d, dest, args.reference, args.center)
    text = json.dumps(result, indent=2, allow_nan=False)+"\n"
    (dest/"results.json").write_text(text)
    if args.archive:
        (HERE/f"evidence/{args.name}.json").write_text(text)
    print(result["verdict"], result["errors"], result["fixed_capture"])
    return int(result["verdict"] != "pass")


if __name__ == "__main__":
    raise SystemExit(main())
