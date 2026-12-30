"""Stress the parity matrix with input history, skew, noise and threshold shifts."""

from bisect import bisect_left
from dataclasses import dataclass
from argparse import ArgumentParser
from itertools import groupby
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.fused import candidate, run as bench
from surfing.tile.trace import edges
from surfing.tile import run
from surfing.cells.characterize import CORNERS, measure


@dataclass(frozen=True)
class Trial:
    kind: str
    word: int
    phase: float | None = -20
    early: int | tuple[int,...] = -1
    skew: float = 0
    noisy: int = -1
    noise: int = 0

    def arrival(self, t):
        return t

    def drive(self, t, c, pins, pulses):
        early = self.early if isinstance(self.early, tuple) else (self.early,)
        for i in range(3):
            pin = 2*i + 1 - (self.word >> i & 1)
            start = t - (c.width*self.skew/100 if i in early else 0)
            pulses[pins[pin]].append((start, c.width, c.volts))
            if self.noisy == i:
                pulses[pins[pin ^ 1]].append((start, c.width, c.volts*self.noise/100))
        if self.phase is not None:
            pulses['fast'].append((t - self.phase*c.width/100, c.fast, c.volts))


def trials(stress):
    for word in bench.transitions():
        yield Trial('history', word)
    for phase in (None, -60, -40, -20, 0, 20, 40):
        for word in range(8):
            yield Trial('phase', word, phase)
    if stress:
        for skew in (25, 50, 75, 100):
            for i in range(3):
                for word in range(8):
                    yield Trial('skew', word, early=i, skew=skew)
        for noise in (10, 20, 25, 30, 35, 40, 45):
            for i in range(3):
                for word in (0, 7):
                    yield Trial('noise', word, noisy=i, noise=noise)


def source(pin, pulses, c):
    if not pulses:
        return f'V{pin} {pin} 0 0'
    lines = [f'V{pin} {pin} 0 PWL(0 0']
    for t, width, volts, *edge in pulses:
        slew = edge[0] if edge else c.slew
        a, b = t-slew/2, t+width-slew/2
        lines.append(f'+ {a}p 0 {a+slew}p {volts} {b}p {volts} {b+slew}p 0')
    lines[-1] += ')'
    return '\n'.join(lines)


def deck(corner, shift, load, tests, period=None, offset=None):
    c = CORNERS[corner]
    period = run.CORNERS[corner][2] if period is None else period
    offset = 1.5*c.width if offset is None else offset
    slots = [i*period + offset for i in range(len(tests))]
    pins = [p for k in 'abc' for p in bench.rails(k)]
    pulses = {p:[] for p in [*pins, 'fast']}
    for t, test in zip(slots, tests, strict=True):
        test.drive(t, c, pins, pulses)
    lines = ['SKY130 parity sensitivity', '.option scale=1u klu', f'.temp {c.temp}',
             '.param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0',
             '.include "models.spice"', '.include "and.spice"', '.include "dual.spice"',
             '.include "parity.spice"', f'Vdd vdd 0 {c.volts}',
             *(source(pin, seq, c) for pin, seq in pulses.items()),
             'Xdut at af bt bf ct cf fast yt yf vdd sxor3',
             f'Ct yt 0 {load}f', f'Cf yf 0 {load}f',
             '.control', 'set num_threads=1']
    if shift:
        for pin in ['at1', 'at0', 'af1', 'af0', 'bt1', 'bt0', 'bf1', 'bf0', 'ct', 'cf']:
            param = f'@m.xdut.x{pin}.mfet[delvto]'
            lines.extend([f'alter {param} = {shift/1000}', f'print {param}'])
    stop = period*len(tests)+1
    lines += [f'tran {c.step}p {stop}p 0 {c.step}p',
              'write trace.raw v(yt) v(yf) v(xdut.gt) v(xdut.gf) v(xdut.xt.pre) v(xdut.xf.pre)',
              'quit', '.endc', '.end', '']
    return '\n'.join(lines), slots, period, stop


def sample(corner, shift, load, cell, read, tests, dest, period=None, offset=None):
    if cell in candidate.LAYOUTS and shift:
        raise ValueError('the extracted stack uses numbered device names')
    body, slots, period, stop = deck(corner, shift, load, tests, period, offset)
    metadata = candidate.stage(dest, corner, cell, body, read)
    params = [float(x.split()[-1]) for x in (dest/'run.log').read_text().splitlines()
              if '[delvto]' in x]
    if params != [shift/1000]*(10 if shift else 0):
        raise ValueError('incorrect threshold perturbation')
    time, data = bench.read_raw(dest/'trace.raw', stop)
    pre = 'xdut.x{}_pre' if cell in candidate.LAYOUTS else 'xdut.x{}.pre'
    samples = [data[p] for p in ['yt', 'yf', 'xdut.gt', 'xdut.gf', pre.format('t'), pre.format('f')]]
    failures = []
    results = []
    for i, (test, t) in enumerate(zip(tests, slots)):
        lo, hi = bisect_left(time, i*period), bisect_left(time, (i+1)*period)
        rows = [[time[j]*1e-12, *(a[j] for a in samples)] for j in range(lo, hi)]
        t = test.arrival(t)
        result = measure(rows, test.word.bit_count() % 2, t, CORNERS[corner])
        results.append((test, result))
        if test.kind == 'history' and result is None:
            pin = 'yf' if test.word.bit_count()%2 else 'yt'
            trace = data[pin][lo:hi]
            marks = edges(time[lo:hi], trace, CORNERS[corner].volts/2)
            active = data['yt' if pin == 'yf' else 'yf'][lo:hi]
            failures.append(dict(index=i, previous=tests[i-1].word if i else None, word=test.word,
                                 active_peak_v=round(max(active), 5),
                                 wrong_rail=pin, peak_v=round(max(trace), 5),
                                 rise_ps=[round(x-t, 3) for x in marks['rise_ps']],
                                 fall_ps=[round(x-t, 3) for x in marks['fall_ps']]))
    return results, failures, metadata


def simulate(corner, shift=0, load=7, cell='parity', read=False):
    tests = list(trials(shift == 0))
    dest = bench.BUILD / f'{cell}_{corner}_{shift}_{load}'
    results, failures, metadata = sample(corner, shift, load, cell, read, tests, dest)

    def group(row):
        test = row[0]
        return test.kind, getattr(test, test.kind, None)
    summary = {}
    for (kind, setting), batch in groupby(results, group):
        batch = list(batch)
        passed = [row for _,row in batch if row]
        row = dict(passed=len(passed), tested=len(batch))
        if passed:
            row.update(delay_ps=bench.bounds(d for d,*_ in passed), width_ps=bench.bounds(x[1] for x in passed),
                       recovery_ps=max(x[2] for x in passed), wrong_peak_fraction=max(x[3] for x in passed))
        if len(passed) != len(batch):
            row['first_failure'] = vars(next(test for test, x in batch if x is None))
        if kind == 'history':
            summary[kind] = row
        else:
            label = str(setting) if setting is not None else 'off'
            summary.setdefault(kind, {})[label] = row
    summary.update(corner=corner, load_ff=load, shift_mv=shift, **metadata)
    summary['history']['failures'] = failures
    (dest/'result.json').write_text(json.dumps(summary,indent=2)+'\n')
    return summary


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--cell', choices=['parity', 'layout', 'keeper', 'keeper_layout'], default='parity')
    parser.add_argument('--corner', choices=CORNERS, action='append')
    parser.add_argument('--read', action='store_true', help='check staged decks and remeasure traces')
    args = parser.parse_args()
    run.sweep.fetch_models()
    results = []
    for shift in ((0,) if args.cell in candidate.LAYOUTS else (0, -25, 25)):
        for corner in args.corner or CORNERS:
            row = simulate(corner, shift, cell=args.cell, read=args.read)
            print(corner, shift, row['history']['passed'], 'of', row['history']['tested'], flush=True)
            results.append(row)
    dest = bench.BUILD / f'aperture_{args.cell}.json'
    dest.write_text(json.dumps(results,indent=2)+'\n')


if __name__ == '__main__':
    main()
