"""Plot the two tile pulses from the archived five-cell tests."""

import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.fused import drivers

BUILD = drivers.ap.bench.BUILD
INK, SUBTLE, GRID = '#172c40', '#41586d', '#cdd9e0'
COLORS = ('#a03e20', '#006e68')


def traces(row):
    part = row['part']
    c = drivers.ap.CORNERS[row['corner']]
    events = part['records'][-1]['expected']
    pins = [drivers.names(g['id'])[1-bit] for g,bit in zip(part['cells'], events, strict=True)]
    for mode in row['modes']:
        wide = mode['wide']
        if mode != drivers.simulate(row, part, wide, read=True):
            raise ValueError('regenerate drivers.json before plotting')
        _, origins, stop = drivers.deck(row, part, wide)
        folder = f"drivers_1.15_{row['corner']}_tile_324_{int(wide)}"
        time, v = drivers.ap.bench.read_raw(BUILD/folder/'trace.raw', stop)
        yield [t-origins[-1] for t in time], [[s/c.volts for s in v[p]] for p in pins]


def figure():
    rows = json.loads((HERE/'drivers.json').read_text())
    out = ['<svg xmlns="http://www.w3.org/2000/svg" width="1120" height="680" viewBox="0 0 1120 680" role="img">',
           '<title>Measured parity pulses at two tile inputs</title>',
           '<desc>Longer buffer pulses increase overlap at the extracted three-input parity '
           'cell. With the modified reset, the sum exceeds 90% of supply at TT and SS.</desc>',
           '<rect width="1120" height="680" fill="white"/>',
           '<g font-family="DejaVu Sans, sans-serif">']

    def label(x, y, text, size=15, color=INK, anchor='start', weight=400):
        out.append(f'<text x="{x:.1f}" y="{y}" font-size="{size}" fill="{color}" '
                   f'text-anchor="{anchor}" font-weight="{weight}">{text}</text>')

    def line(x1, y1, x2, y2, color=GRID, width=1, dash='none'):
        out.append(f'<line x1="{x1:.1f}" y1="{y1}" x2="{x2:.1f}" y2="{y2}" '
                   f'stroke="{color}" stroke-width="{width}" stroke-dasharray="{dash}"/>')

    label(30, 37, 'What the buffer reset changes', 25, weight=700)
    label(30, 65, 'Each trace shows the active rail as a fraction of supply.', 16, SUBTLE)
    for x, name, color in zip((713, 880), ('Standard', 'Modified reset'), COLORS):
        line(x, 45, x+34, 45, color, 4)
        label(x+45, 51, name, 16, color, weight=700)
    line(30, 86, 1090, 86)
    line(560, 104, 560, 636)

    for k, (corner, step) in enumerate((('tt', 100), ('ss', 300))):
        row, = [r for r in rows if r['spine_um'] == 1.15 and r['design'] == 'tile'
                and r['launches'] == 324 and r['corner'] == corner]
        left = 106 + k*550
        right = left+421
        c = drivers.ap.CORNERS[corner]
        test = row['launches_ps'][-1]

        def x(t):
            return left + (1+t/step)*(right-left)/6

        label(left-77, 121, f"{corner.upper()}   {c.volts:.2f} V   ·   Tile node {row['node']}"
              f"   ·   Launch {test['launch']}", 18, weight=700)
        for tick in range(-1,6):
            t = tick*step
            line(x(t), 143, x(t), 598, '#a0b2be' if tick==0 else '#e4eaef')
            label(x(t), 625, str(t).replace('-', '−'), 14, SUBTLE, 'middle')
        for bottom, name in zip((209, 291, 373), ('A', 'B', 'C')):
            label(left-25, bottom-21, name, 18, anchor='end', weight=700)
            line(left, bottom, right, bottom)
            line(left, bottom-27, right, bottom-27, GRID, dash='4 4')
        label(left-77, 425, 'Overlap', 15, weight=700)
        label(left-77, 469, 'Sum peak', 15, weight=700)
        for pct in (0,50,90):
            y = 598-pct
            line(left, y, right, y, '#93a5b0' if pct==90 else GRID, dash='4 4' if pct else 'none')
            label(left-16, y+5, f'{pct}%', 14, SUBTLE, 'end')
        for j, ((time, data), mode, color) in enumerate(zip(traces(row), row['modes'], COLORS, strict=True)):
            event = mode['measured'][-1]
            peak = event['events'][-1]['active_v']
            label(left+27+147*j, 469, f'{peak:.3f} V', 18, color, weight=700)
            start = max(p['rise_ps'] for p in event['events'][:3])
            overlap = event['overlap_ps']
            end = x(start+overlap)
            line(x(start), 407+j*23, end, 407+j*23, color, 7)
            label(end+9, 412+j*23, f'{overlap:.1f} ps', 14, color, weight=700)
            for n, bottom in ((0,209),(1,291),(2,373),(4,598)):
                height = 100 if n==4 else 54
                points = ' '.join(f'{x(t):.1f},{bottom-height*v:.1f}'
                                  for t,v in zip(time,data[n],strict=True) if -step<=t<=5*step)
                out.append(f'<polyline points="{points}" fill="none" stroke="{color}" '
                           'stroke-width="2.4" stroke-linejoin="round"/>')
    label(560, 662, 'Time from the local timing pulse’s half-supply crossing (ps)', 16, SUBTLE, 'middle')
    return '\n'.join([*out, '</g>', '</svg>', ''])


if __name__ == '__main__':
    (BUILD/'waveforms.svg').write_text(figure())
