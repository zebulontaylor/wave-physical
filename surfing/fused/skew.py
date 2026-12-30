"""Replay asymmetric input pulses and check the overlap table after a C transition."""

from argparse import ArgumentParser
from dataclasses import dataclass
from itertools import combinations
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.fused import aperture as ap

import optimized

SCHEDULES = HERE.parents[2]/'wave-eda/surfing/native/results'
FILES = {'.95':'keeper', '1.15':'keeper115'}
GAIN = {'tt':1.32, 'ff':1.24, 'ss':1.51}


def cases(spine):
    """The native replay records the launch with least overlap and its predecessor."""
    result = json.loads((SCHEDULES/f'{FILES[spine]}.json').read_text())
    for limit in result['limits']:
        if limit['gate']['op'] != 'sxor3':
            continue
        settings = {row['period_ps'] for row in result['cases']
                    if row['name'] == limit['name'] and row['corner'] == limit['corner']}
        if len(settings) != 1:
            raise ValueError('ambiguous replay period')
        graph = optimized.build(limit['name'], 'fused')
        gates = {node['id']:node for node in graph['nodes']}
        gate = limit['gate']
        if gates[gate['id']] != gate:
            raise ValueError('replay gate differs from fused graph')
        drivers = [gates[pin]['op'] for pin in gate['args']]
        yield dict(corner=limit['corner'], design=limit['name'], launches=limit['launches'],
                   spine_um=float(spine), drivers=drivers,
                   node=limit['gate']['id'], load_ff=1+5*limit['fanout'], period_ps=settings.pop(),
                   launches_ps=limit['rows'])


@dataclass(frozen=True)
class Pulse:
    word: int
    rises: list
    widths: list
    fast: float
    fast_slew: float
    slew: float
    widened: bool = False
    kind: str = 'history'

    def arrival(self, t):
        return t + max(self.rises)

    def drive(self, t, c, pins, pulses):
        # Convert a measured 20–80% duration to a linear full-swing duration.
        pulses['fast'].append((t, self.fast, c.volts, self.fast_slew/.6))
        for i, (rise, width) in enumerate(zip(self.rises, self.widths)):
            pin = pins[2*i + 1 - (self.word >> i & 1)]
            pulses[pin].append((t+rise, width, c.volts, self.slew))


def replay(spec, cell):
    nominal = ap.CORNERS[spec['corner']].slew
    tests = []
    settings = [(1, False), (.75, False), (1.25, False)]
    if cell == 'keeper_layout':
        settings.append((1, True))
    for scale, widened in settings:
        for row in spec['launches_ps']:
            # The replay writes A first. The deck packs A into bit zero.
            word = int(row['pattern'][::-1], 2)
            widths = [w*GAIN[spec['corner']] if widened and op == 'sbuf' else w
                      for w,op in zip(row['width_ps'], spec['drivers'], strict=True)]
            tests.append(Pulse(word, row['rise_minus_fast_ps'], widths,
                               row['fast_width_ps'], row['fast_slew_ps'], scale*nominal, widened))
    return tests


def witness(spec, cell, read):
    tests = replay(spec, cell)
    name = f"{spec['corner']}_{spec['design']}_{spec['launches']}"
    dest = ap.bench.BUILD / f"witness{spec['spine_um']}_{name}_{cell}"
    # Leave room in the slow-corner slot to observe reset after the late C input.
    offset = 465 if spec['corner'] == 'ss' else None
    rows, bad, meta = ap.sample(spec['corner'], 0, spec['load_ff'], cell, read, tests, dest,
                               period=spec['period_ps'], offset=offset)
    events = []
    for pulse, result in rows:
        overlap = min(t+w for t,w in zip(pulse.rises, pulse.widths))-max(pulse.rises)
        row = dict(word=pulse.word, slew_ps=pulse.slew, overlap_ps=round(overlap, 4))
        if pulse.widened:
            row['buffer_width_scale'] = GAIN[spec['corner']]
        if result:
            row.update(delay_ps=result[0], width_ps=result[1], recovery_ps=result[2],
                       wrong_peak_fraction=result[3])
        events.append(row)
    return dict(**spec, events=events, failures=bad, **meta)


def overlap_tests(corner):
    """Alternate a preceding word and a stressed word, holding B and toggling C."""
    table = json.loads((HERE/'keeper'/f'{corner}.json').read_text())
    c = ap.CORNERS[corner]
    limit = max(row['min_overlap_ps'] for row in table['cells'] if row['load_ff'] == 11)
    tests = []
    phase = -100*round(c.width/6)/c.width
    for overlap in (limit, limit+round(c.width/10)):
        for n in (1,2):
            for pins in combinations(range(3), n):
                for word in range(8):
                    for delta in (4, 5):
                        tests.append(ap.Trial('history', word^delta, phase))
                        tests.append(ap.Trial('history', word, phase, pins,
                                              100*(c.width-overlap)/c.width))
    return tests


def stress(corner, read):
    tests = overlap_tests(corner)
    dest = ap.bench.BUILD / f'overlap_{corner}'
    rows, bad, meta = ap.sample(corner, 0, 11, 'keeper', read, tests, dest)
    grid = {}
    for i, (test, result) in enumerate(rows):
        overlap = round(ap.CORNERS[corner].width*(1-test.skew/100))
        early = len(test.early) if i%2 else 0
        key = (overlap, early)
        group = grid.setdefault(key, dict(overlap_ps=overlap, early=early, tested=0, passed=0))
        group['tested'] += 1
        group['passed'] += int(result is not None)
        if result is None and 'first_failure' not in group:
            group['first_failure'] = next(x for x in bad if x['index'] == i)
            group['first_failure']['early_pins'] = test.early
    return dict(corner=corner, cases=list(grid.values()), **meta)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--read', action='store_true')
    parser.add_argument('--spine', choices=FILES, default='.95')
    parser.add_argument('--witness-only', action='store_true')
    args = parser.parse_args()
    ap.run.sweep.fetch_models()
    results = [witness(spec, cell, args.read) for spec in cases(args.spine) for cell in ('keeper','keeper_layout')]
    for case in results:
        print(case['corner'], case['design'], case['launches'], case['cell'], len(case['failures']), 'failed pulses', flush=True)
    dest = ap.bench.BUILD / ('witness.json' if args.spine == '.95' else 'witness115.json')
    dest.write_text(json.dumps(results,indent=2)+'\n')
    if not args.witness_only:
        rows = []
        for corner in ap.CORNERS:
            row = stress(corner, args.read)
            rows.append(row)
            print(corner, row['cases'], flush=True)
        (ap.bench.BUILD/'overlap.json').write_text(json.dumps(rows,indent=2)+'\n')


if __name__ == '__main__':
    main()
