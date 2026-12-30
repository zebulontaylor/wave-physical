"""Extract a short arithmetic slice and its boundary events from the 5% witness."""

from collections import Counter
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
PHYSICAL = HERE.parents[2]
BUILD = PHYSICAL / "build/surfing/width"
sys.path.insert(0, str(PHYSICAL.parent / "wave-eda"))
from surfing.bounds.cases import hashes, load
from surfing.bounds.reduced import CUT, perturb, report
from surfing.bounds.witness import WORDS, field, trial
from surfing.model import arithmetic, replay
from surfing.operating import schedule

OUTPUT_BITS = {1740: 8, 1751: 7, 1752: 9}
FULL = (1 << 64) - 1
STREAM = (*WORDS, *WORDS, FULL, *WORDS, 0)
# Prime bit 8 high before the second witness so a missed pulse changes the stored bit.
SHORT = (*WORDS, FULL, WORDS[1], 0)
PPM = 50_000


def fixture(corner, label=None):
    profile = "fanout/1.15/2450" if label else "fanout/1.15"
    case = load("tile", corner, profile)
    graph = case.graph
    nodes = {n["id"]: n for n in graph["nodes"]}
    fanout = Counter(i for n in graph["nodes"] for i in n["args"])
    used = Counter(i for k in CUT for i in nodes[k]["args"])
    if any(used[i] != fanout[i] for i in CUT):
        raise ValueError("a load is missing from the cut")
    if any(graph["outputs"][k] != i for i, k in OUTPUT_BITS.items()):
        raise ValueError("unexpected output numbering")
    pins = sorted(set(used)-set(CUT))
    stream = SHORT if label else STREAM
    timing, inputs, rx = schedule(graph, case.chain, case.io, stream)
    variation = perturb(case, label) if label else {"scale": field(graph, PPM)}
    if label and any(variation["scale"][n] != 1 or variation["skew"][n] != 0 for n in CUT):
        raise ValueError("expected variation outside the simulated gates")
    run = replay(graph, case.cells, timing, inputs, receiver=rx, trace=True, **variation)
    target = report(case, label) if label else trial(case, PPM)
    if (target["active_pins"] != [1604, 1602] or
            label != "nominal" and target["first_failure"]["node"] != 1649):
        raise ValueError("the expected overlap witness has changed")
    records = []
    for j, row in enumerate(run["trace"]):
        k = min(j, len(timing["pulses"])-1)
        leaf = case.chain["leaves"][k]
        root = timing["root_ps"][0] + j*timing["period_ps"]
        taps = {str(i): [round(leaf["rise_ps"][i]-timing["root_ps"][k], 3),
                         leaf["width_ps"][i], leaf["slew_ps"][i]] for i in range(10, 15)}
        events = {str(i): [row[i]["bit"], round(row[i]["rise_ps"]-root, 3),
                           round(row[i]["width_ps"], 3)] for i in pins + list(CUT)}
        product = arithmetic().reference("tile", stream[j])
        if any(events[str(i)][0] != ((product >> k) & 1) for i, k in OUTPUT_BITS.items()):
            raise ValueError("arithmetic mismatch")
        records.append(dict(events=events, taps=taps))
    if len(records) != len(stream):
        raise ValueError("truncated replay")
    return dict(corner=corner, profile=profile, inputs_sha256=hashes(case),
                period_ps=timing["period_ps"], words=list(stream), pins=pins,
                cells=[nodes[n] for n in CUT], records=records, target=target)


def main():
    BUILD.mkdir(exist_ok=True, parents=True)
    data = {c: fixture(c) for c in ("tt", "ff", "ss")}
    for key in ("strong", "seven", "nominal"):
        data[key] = fixture("ss", key)
    (BUILD/"fixture.json").write_text(json.dumps(data, indent=2, allow_nan=False)+"\n")
    for c, d in data.items():
        print(c, d["pins"], d["target"]["margin_ps"])


if __name__ == "__main__":
    main()
