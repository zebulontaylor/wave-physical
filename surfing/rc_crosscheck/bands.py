"""Draw the folded-dot common Q windows directly from the archived measurements."""

from math import ceil, floor
from pathlib import Path
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.rc_crosscheck.compare import HERE, sources
from surfing.rc_crosscheck.plot import label, line

CASES = (("640 ps · Six words", "tt640", "tt640/folded_flat.json"),
         ("680 ps · Six words", "tt680", "tt680/folded_flat.json"),
         ("680 ps · Carry", "carry680", "tt680/folded_carry_flat.json"))


def records():
    for title, trial, path in CASES:
        ref = sources("folded")[0].with_name(f"routed_{trial}.json")
        rows = json.loads(ref.read_text()), json.loads((HERE/path).read_text())
        if rows[0]["deck_sha256"] != rows[1]["annotation"]["reference_deck_sha256"]:
            raise ValueError("mismatched distributed and flat extracts")
        yield title, rows


def render(cases):
    bands = [row["common_q_bands_ps"][0] for _, rows in cases for row in rows]
    start = floor((min(b[0] for b in bands)-10)/50)*50
    end = ceil((max(b[1] for b in bands)+10)/50)*50

    def x(t):
        return round(206 + (t-start)*490/(end-start), 1)

    print('<svg xmlns="http://www.w3.org/2000/svg" width="1020" height="394" '
          'viewBox="0 0 1020 394" font-family="DejaVu Sans, sans-serif">')
    print('<title>Folded dot. Shared Q windows at TT, 1.8 V and 25 °C.</title>')
    print('<rect width="100%" height="100%" fill="#fff"/>')
    label(20, 26, "Folded dot", 16, weight=700)
    label(450, 26, "Common Q band after launch (ps)", 16, "middle", 700)
    for xx, name in ((765, "Reset (V)"), (865, "Peak (V)"), (964, "Result")):
        label(xx, 26, name, 15, "middle", 700)
    for t in range(start, end+1, 50):
        label(x(t), 50, t, 13, "middle")
        line(x(t), 58, x(t), 351)
    for j, (title, rows) in enumerate(cases):
        yy = 72+j*103
        label(20, yy, title, 15, weight=700)
        for i, (name, row) in enumerate(zip(("Distributed RC", "Flat Magic"), rows)):
            y = yy+21+31*i
            label(20, y+5, name)
            (a, b), = row["common_q_bands_ps"]
            line(x(a), y, x(b), y, ("#cde2f8", "#b4ece1")[i], 25)
            label(x((a+b)/2), y+5, f"{a:.1f}–{b:.1f}", 14, "middle")
            c = row["fixed_read_ps"]
            for t in (c-20, c+20):
                line(x(t), y-15, x(t), y-8, "#ad6011", 3)
                line(x(t), y+8, x(t), y+15, "#ad6011", 3)
            reset = row["data_extrema"]["highest_trough"]["v"]
            peak = min(row["data_extrema"]["lowest_peak"]["v"],
                       row["quality"]["timing"]["min_peak"]["volts"])
            for xx, v, good in ((765, reset, reset < .18), (865, peak, peak >= 1.62)):
                label(xx, y+5, f"{v:.5f}", 14, "middle", 400, "#253653" if good else "#a01b50")
            passed = row["verdict"] == "pass"
            label(964, y+5, row["verdict"].title(), 15, "middle", 700,
                  "#00634d" if passed else "#a01b50")
    label(20, 380, "Orange marks show the earliest and latest fixed reads. "
          "Reset must be below 0.18 V and peak at least 1.62 V.", 14)
    print("</svg>")


if __name__ == "__main__":
    render(list(records()))
