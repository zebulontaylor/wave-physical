"""Keep source-linked samples of the last parity recovery and receiver startup."""

from argparse import ArgumentParser
from bisect import bisect_left, bisect_right
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_rc.deck import BUILD, HERE, digest
from surfing.tile.trace import edges, events, payload_sha256, read_raw


def witness(case):
    result = json.loads((HERE/f"evidence/{case}.json").read_text())
    folder = BUILD/case
    raw = folder/"trace.raw"
    if digest(folder/"run.sp") != result["deck_sha256"] or payload_sha256(raw) != result["samples_sha256"]:
        raise ValueError("changed simulated circuit or trace")
    source = result["source"]
    time, values = read_raw(raw, source["stop_ps"])
    vdd = result["supply_v"]
    if result["annotation"]["route"] not in ("cut2_tx2", "cut2_guide") or len(source["words"]) != 6 or vdd != 1.8:
        raise ValueError("expected the six-word local TX2 tile at TT")
    pair = ["t574", "n574"]
    pulses = events(pair, {pin:edges(time, values[pin], .5*vdd) for pin in pair})
    if [bit for _, _, bit in pulses] != [0,1,0,0,0,0]:
        raise ValueError("unexpected parity sequence")
    a, b = pulses[-2:]
    lo, hi = bisect_right(time, a[0]+a[1]), bisect_left(time, b[0])
    indices = range(lo, hi)
    root = source["rise_ps"] + 5*source["period_ps"]
    trough, index = min((max(values[p][k] for p in pair), k) for k in indices)
    joint = sum(max(values[p][k] for p in pair) < .1*vdd for k in indices)
    # Include one complete trough, with both bracketing half-supply samples.
    reset = [[round(time[k]-root, 3), *(round(values[p][k], 6) for p in pair)]
             for k in range(lo-1, hi+1)]
    # The first received pulse marks the end of the pre-data interval.
    receiver_pins = [f"pin_xrx{i}_zero" for i in range(40)]
    end = min(edges(time, values[p], .5*vdd)["rise_ps"][0] for p in receiver_pins)
    startup = {}
    for i in range(40):
        pin = f"q{i}"
        peak, k = max((values[pin][j], j) for j in range(bisect_left(time, end)))
        if peak > .1*vdd:
            startup[pin] = dict(peak_v=round(peak, 6), time_ps=round(time[k], 3))
    return dict(source=case, samples_sha256=result["samples_sha256"], root_ps=root,
                period_ps=source["period_ps"], first_receiver_ps=end, early_q_above_10pct=startup,
                trough_v=round(trough, 6), trough_ps=round(time[index], 3), joint_reset_samples=joint,
                columns=["offset_from_final_clock_ps", "t574_v", "n574_v"], reset=reset)


def plot(records):
    """Plot the larger sample of each rail pair during the final recovery."""
    def x(ps):
        return 76 + 720*(ps-360)/320

    def y(volts):
        return 380 - 260*volts

    rows = ['<svg xmlns="http://www.w3.org/2000/svg" width="840" height="454" '
            'viewBox="0 0 840 454" role="img" aria-labelledby="title">',
            '<title id="title">Larger of t574 and n574 between the last two repeated zeros</title>',
            '<rect width="840" height="454" fill="#ffffff"/>',
            '<g font-family="sans-serif" font-size="15" fill="#183345">',
            '<text x="24" y="32" font-size="21" font-weight="bold">Gate 574 resets at 640 ps after rerouting</text>',
            '<text x="24" y="59">Higher of the two rails between repeated zeros · Same devices and placement · TT, 1.8 V</text>',
            '<text x="26" y="104" font-weight="bold">V</text>',
            '<text x="436" y="439" text-anchor="middle">Time after the final root edge (ps)</text>']
    for tick in range(6):
        pos = y(tick/5)
        rows.append(f'<path d="M76 {pos}h720" stroke="#ccd6dd"/>')
        rows.append(f'<text x="64" y="{pos+5}" text-anchor="end">{tick/5:.1f}</text>')
    for tick in range(360, 681, 40):
        rows.append(f'<text x="{x(tick)}" y="406" text-anchor="middle">{tick}</text>')
    rows.append(f'<path d="M76 {y(.18)}h720" stroke="#283d4f" stroke-dasharray="5 4"/>')
    rows.append(f'<text x="83" y="{y(.18)+19}">0.180 V limit</text>')
    colors = ("#b44215", "#2764ad", "#007168")
    for index, (data, color) in enumerate(zip(records, colors, strict=True)):
        left = 54 + index*258
        points = " ".join(f"{x(t):.2f},{y(max(a,b)):.2f}" for t,a,b in data["reset"])
        rows.append(f'<polyline fill="none" stroke="{color}" stroke-width="3" points="{points}"/>')
        t, a, b = min(data["reset"], key=lambda row:max(row[1:]))
        rows.append(f'<circle cx="{x(t):.2f}" cy="{y(max(a,b)):.2f}" r="5" fill="{color}"/>')
        route = "Guided" if data["source"].startswith("guide") else "Original"
        label = f'{route} {data["period_ps"]} ps · {max(a,b):.3f} V'
        rows.append(f'<text fill="{color}" x="{left}" y="96" font-weight="bold">{label}</text>')
    return "\n".join([*rows, "</g></svg>"])


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=["tile640_coupled", "tile680_coupled", "guide640_coupled", "plot"])
    case = parser.parse_args().case
    if case == "plot":
        records = [json.loads((HERE/f"evidence/{key}_witness.json").read_text())
                   for key in ("tile640", "tile680", "guide640")]
        print(plot(records))
    else:
        print(json.dumps(witness(case), indent=2, allow_nan=False))
