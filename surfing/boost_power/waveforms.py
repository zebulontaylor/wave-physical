"""Compare sampled weak and upgraded voltages on two development launches."""

from argparse import ArgumentParser
from html import escape
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.boost_power.probe import incoming

TEAL = "#007566"
RED = "#bb4b29"
GRAY = "#546375"


def draw(root):
    weak, strong = (incoming(root, kind) for kind in ("weak", "drive"))
    rows = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1040 660" role="img" '
        'aria-labelledby="title description">',
        '<title id="title">Waveforms from the 680 ps development burst</title>',
        '<desc id="description">Extra output drive raises the loaded pulse above 1.62 V. '
        'The reset pulse widens and bit 8 clears before the read interval.</desc>',
        '<rect width="1040" height="660" fill="white"/>',
        '<g font-family="DejaVu Sans, sans-serif" font-size="13" fill="#192636">',
    ]

    def label(x, y, value, size=13, anchor="start", fill="#192636", weight=400):
        rows.append(f'<text x="{x}" y="{y}" font-size="{size}" text-anchor="{anchor}" '
                    f'fill="{fill}" font-weight="{weight}">{escape(value)}</text>')

    def trace(points, color, width=1, dash="none"):
        points = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
        rows.append(f'<polyline points="{points}" fill="none" stroke="{color}" '
                    f'stroke-width="{width}" stroke-dasharray="{dash}"/>')

    label(36, 38, "The loaded parity pulse and bit 8 reset", 22, weight=700)
    label(36, 65, "TT at 1.8 V   ·   680 ps between launches   ·   Time from the indicated root edge", 14, fill=GRAY)
    for col, title, color, dash in ((0, "Weak only", RED, "7 4"), (1, "Selected drive", TEAL, "none")):
        left = 695 + 146 * col
        trace([(left, 35), (left + 32, 35)], color, 3, dash)
        label(left + 42, 40, title)
    for row, idx, lo, hi, step, heading, pins in (
        (0, 6, 400, 1400, 200, "Launch 7", (("t140", "17.56 fF pair maximum"), ("n216", "32.81 fF on this rail"))),
        (1, 2, 1500, 2200, 100, "Launch 3", (("pin_xrx8_zero", "Bit 8 reset"), ("q8", "Bit 8 stored value"))),
    ):
        for col, (pin, title) in enumerate(pins):
            x0, y0 = 82 + 501 * col, 139 + 270 * row
            width, height = 419, 176

            def x(delay):
                return x0 + width * (delay - lo) / (hi - lo)

            def y(volts):
                return y0 + height * (1.95 - volts) / 2.1

            label(x0, y0 - 18, f"{heading}   ·   {pin}   ·   {title}", 14, weight=700)
            if pin == "q8":
                rows.append(f'<rect x="{x(1980)}" y="{y0}" width="{x(2020)-x(1980)}" '
                            f'height="{height}" fill="#d4ede6"/>')
            for tick in range(lo, hi + 1, step):
                trace([(x(tick), y0), (x(tick), y0 + height)], "#e4e9ef")
                label(x(tick), y0 + height + 17, str(tick), 12, "middle", GRAY)
            label(x0 + width / 2, y0 + height + 38, "Delay (ps)", 12, "middle", GRAY)
            for voltage in (0, 0.9, 1.8):
                trace([(x0, y(voltage)), (x0 + width, y(voltage))], "#cdd7df")
                label(x0 - 8, y(voltage) + 4, f"{voltage:g} V", 12, "end", GRAY)
            limit = 1.62 if row == 0 else 0.18
            trace([(x0, y(limit)), (x0 + width, y(limit))], "#8892a0", 1, "3 3")
            if row == 0:
                label(x0 + (146 if col else 6), y(limit) + 15, "1.62 V", 12, fill=GRAY)
            elif pin == "q8":
                label(x(2000), y(1.22), "Read ±20 ps", 12, "middle", TEAL)
            for (d, time, values, _), color, dash in ((strong, TEAL, "none"), (weak, RED, "7 4")):
                src = d["source"]
                root_ps = src["rise_ps"] + idx * src["period_ps"]
                samples = [(x(t - root_ps), y(v)) for t, v in zip(time, values[pin], strict=True)
                           if lo <= t - root_ps <= hi]
                trace(samples, color, 2.5, dash)
    rows.extend(["</g>", "</svg>", ""])
    return "\n".join(rows)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    root = parser.parse_args().root
    (root / "waveforms.svg").write_text(draw(root))
