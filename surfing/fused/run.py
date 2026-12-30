"""Compare one-stage and two-stage dual-rail full adders on a local timing spine."""

import argparse
from bisect import bisect_left
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
sys.path.insert(0, str(SURF.parent))
from surfing.area.count import Library
from surfing.area.estimate import cost_groups
from surfing.cells.characterize import CORNERS, source
from surfing.fused import candidate
from surfing.layout.deck import remap, shared
from surfing.pulses.chain import spine
from surfing.tile import run
from surfing.tile.trace import edges, events, read_raw, widths

BUILD = run.sweep.BUILD / 'fused'
PILOT = [*range(8), 7, 0]
FILES = ['and.spice', 'cells/dual.spice', 'fused/parity.spice', 'pulses/chain.spice']


def transitions():
    """An Euler tour of the eight words includes all repeats and complements."""
    next_words = [list(range(8)) for _ in range(8)]
    path = [0]
    result = []
    while path:
        choices = next_words[path[-1]]
        if choices:
            path.append(choices.pop())
        else:
            result.append(path.pop())
    return result[::-1]


def rails(node):
    return [node + 't', node + 'f']


def network(mode):
    groups = [[(name, 'sbuf', 'd'+name) for name in 'abc']]
    majority = ('k', 'smaj', 'a', 'b', 'c')
    if mode in ('fused', 'keeper'):
        groups.append([('s', 'sxor3', 'a', 'b', 'c'), majority])
    elif mode == 'v1':
        groups.extend([[('p', 'sxor', 'a', 'b'), ('u', 'sbuf', 'c'), majority],
                       [('s', 'sxor', 'p', 'u'), ('h', 'sbuf', 'k')]])
    else:
        raise ValueError(mode)
    carry = 'k' if mode != 'v1' else 'h'
    groups.append([(f'{name}{i}', 'sbuf', name) for name in ('s', carry) for i in range(2)])
    return groups


def expected(word, mode):
    result = {'d'+name: word >> j & 1 for j, name in enumerate('abc')}
    for group in network(mode):
        for name, op, *args in group:
            value = sum(result[a] for a in args)
            result[name] = int(value >= 2) if op == 'smaj' else value % 2
    carry = 'k' if mode != 'v1' else 'h'
    if result['s'] + 2*result[carry] != word.bit_count():
        raise ValueError('incorrect full adder')
    return result


def files(mode, extracted=False):
    if extracted:
        parity = 'keeper' if mode == 'keeper' else 'parity'
        return ['and.spice', 'layout/rails.spice', f'layout/{parity}.spice', 'layout/support.spice']
    return [p.replace('parity.spice', 'keeper.spice') if mode == 'keeper' else p for p in FILES]


def resources():
    """Compare transistor sums and folding at the same HD packing rate."""
    result = {}
    for name in ('v1', 'v1_aligned', 'fused', 'keeper'):
        lib = Library((SURF/p).read_text() for p in files(name))
        groups = network('v1' if name == 'v1_aligned' else name)
        cells = Counter()
        for group in groups[1:-1]:
            for output, op, *args in group:
                if name == 'v1' and output == 'h':
                    continue
                cell = lib.expand('X ' + 'p '*(2*len(args) + 4) + op)
                cells[cell] += 1
        costs = cost_groups(cells, {})
        def total(key):
            return round(sum(row[key] for row in costs.values()), 6)
        result[name] = dict(cells={k:v['instances'] for k,v in costs.items()},
                            transistors=total('transistor_count'),
                            width_um=total('gate_width_um'), folded_um2=total('area_um2'))
    return result


def deck(mode, corner, wn, words, step=None, wire=1, extracted=False):
    c = CORNERS[corner]
    period = run.CORNERS[corner][2]
    step = c.step if step is None else step
    groups = network(mode)
    clocks = [period*(.2+i) for i in range(len(words))]
    starts = [t + .28*c.width for t in clocks]
    stop = clocks[-1] + 1.5*period + 1
    lines = [f'{mode} full adder {corner}', '.option scale=1u klu', f'.temp {c.temp}',
             '.param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0',
             '.include "models.spice"', *(f'.include "{Path(p).name}"' for p in files(mode, extracted)),
             f'Vdd vdd 0 {c.volts}', run.sweep.source('clk', 'clk 0', clocks, period/2,
                                                     [c.volts]*len(words)),
             spine(len(groups), loads=list(map(len, groups)), wn=wn)]
    probes = ['clk']
    for j, name in enumerate('abc'):
        for bit, pin in zip((1, 0), rails('d'+name)):
            pulses = [(t, c.width) for t, w in zip(starts, words) if (w >> j & 1) == bit]
            lines.append(source(pin, pulses, c))
            probes.append(pin)
    for i, group in enumerate(groups):
        probes.append(f'f{i}')
        for name, op, *args in group:
            inputs = [pin for a in args for pin in rails(a)]
            pins = ' '.join([*inputs, f'f{i}', *rails(name)])
            lines.append(f'X{name} {pins} vdd {op}')
            for pin in rails(name):
                cap = 6 if i == len(groups)-1 else wire
                lines.append(f'C{pin} {pin} 0 {cap}f')
                probes.extend([pin, f'x{name}.g{pin[-1]}', f'x{name}.x{pin[-1]}.pre'])
    lines += [f'.save v({p})' for p in probes]
    lines += ['.control', 'set num_threads=1', f'tran {step}p {stop}p 0 {step}p',
              'write trace.raw all', 'quit', '.endc', '.end', '']
    body = '\n'.join(lines)
    if extracted:
        body = remap(body).replace('.xt.pre)', '.xt_pre)').replace('.xf.pre)', '.xf_pre)')
    return body, clocks, period, stop


def bounds(values):
    values = list(values)
    return [round(min(values), 3), round(max(values), 3)]


def measure(mode, corner, words, clocks, period, time, v):
    """Check every event, then report ranges over words and rails."""
    vdd = CORNERS[corner].volts
    groups = network(mode)
    values = [expected(w, mode) for w in words]
    traces = {p: edges(time, samples, vdd/2) for p, samples in v.items() if '.' not in p}
    for pin, seq in traces.items():
        if v[pin][0] >= .1*vdd or v[pin][-1] >= .1*vdd or any(x <= 0 for x in widths(seq)):
            raise ValueError(f'{pin} did not start and finish low')
        if min(seq['peak_v'], default=vdd) < .9*vdd:
            raise ValueError(f'runt pulse on {pin}')
    rises = {}
    for name in values[0]:
        data = events(rails(name), traces)
        if [bit for _, _, bit in data] != [entry[name] for entry in values]:
            raise ValueError(f'wrong pulse sequence on {name}')
        rises[name] = [t for t, _, _ in data]
        if any(not 0 < a-b < period for a, b in zip(rises[name], clocks, strict=True)):
            raise ValueError(f'wrong slot on {name}')
    taps = [traces[f'f{i}']['rise_ps'] for i in range(len(groups))]
    for tap in taps:
        if any(not 0 < a-b < period for a, b in zip(tap, clocks, strict=True)):
            raise ValueError('wrong tap pulse count or slot')
    summary = {}
    for i, group in enumerate(groups):
        for name, op, *args in group:
            event = events(rails(name), traces)
            arrival = [max(stamps) for stamps in zip(*(rises[a] for a in args))]
            delay = [a-b for a, b in zip(rises[name], arrival)]
            phase = [a-b for a, b in zip(arrival, taps[i])]
            width = [b for _, b, _ in event]
            quiet, reset = [], []
            # Start just before the earliest input or timing pulse. The
            # next word can have a different phase, even at fixed period.
            starts = [min(stamps) - .4*CORNERS[corner].slew
                      for stamps in zip(taps[i], *(rises[a] for a in args))]
            starts.append(starts[-1]+period)
            for j, (rise, _, bit) in enumerate(event):
                begin, end = starts[j:j+2]
                lo, hi = bisect_left(time, begin), bisect_left(time, end)
                quiet.append(max(v[rails(name)[bit]][lo:hi])/vdd)
                k = hi-1
                while k > lo and all(v[p][k] < .1*vdd and v[f'x{name}.g{p[-1]}'][k] > .9*vdd
                                     and v[f'x{name}.x{p[-1]}.pre'][k] > .9*vdd for p in rails(name)):
                    k -= 1
                if k == hi-1 or time[k] < rise:
                    raise ValueError(f'{name} failed recovery on word {j}')
                reset.append(time[k+1]-rise)
            summary[name] = dict(cell=op, delay_ps=bounds(delay), phase_ps=bounds(phase),
                                 width_ps=bounds(width), recovery_ps=round(max(reset), 3),
                                 wrong_peak_fraction=round(max(quiet), 4))
    def latency(output):
        return bounds(t-max(a,b,c) for t,a,b,c in zip(rises[output], *(rises[k] for k in 'abc')))
    return dict(hop_ps=[bounds(b-a for a,b in zip(ta,tb)) for ta,tb in zip(taps,taps[1:])],
                sum_ps=latency('s'), carry_ps=latency('k' if mode != 'v1' else 'h'),
                stages=summary)


def simulate(mode, corner, wn, words, step=None, wire=1, read=False, extracted=False):
    suffix = '' if words == PILOT else '_pairs'
    if extracted:
        suffix += '_extracted'
    dest = BUILD / f'{mode}_{corner}_{wn}_{wire}{suffix}'
    body, clocks, period, stop = deck(mode, corner, wn, words, step, wire, extracted)
    inputs = {Path(p).name:(SURF/p).read_text() for p in files(mode, extracted)[1:]}
    if extracted:
        inputs = {name:shared(text) for name,text in inputs.items()}
    inputs['run.sp'] = body
    candidate.simulate(dest, corner, inputs, read)
    time, v = read_raw(dest/'trace.raw', stop)
    if extracted:
        v = {p.replace('.xt_pre','.xt.pre').replace('.xf_pre','.xf.pre'):samples
             for p,samples in v.items()}
    return dict(mode=mode, corner=corner, wn=wn, period_ps=period, wire_ff=wire, extracted=extracted,
                step_ps=step or CORNERS[corner].step,
                deck_sha256=sha256(body.encode()).hexdigest(),
                **measure(mode, corner, words, clocks, period, time, v))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--corner', choices=CORNERS, action='append')
    parser.add_argument('--mode', choices=['v1','fused','keeper'], action='append')
    parser.add_argument('--wn', type=float, default=.8)
    parser.add_argument('--wire', type=float, default=1)
    parser.add_argument('--step', type=float)
    parser.add_argument('--quick', action='store_true')
    parser.add_argument('--extracted', action='store_true')
    parser.add_argument('--read', action='store_true', help='check staged decks and remeasure traces')
    args = parser.parse_args()
    run.sweep.fetch_models()
    words = PILOT if args.quick else transitions()
    results = []
    for mode in args.mode or (['fused','v1'] if args.quick else ['keeper']):
        for corner in args.corner or CORNERS:
            row = simulate(mode, corner, args.wn, words, step=args.step, wire=args.wire,
                           read=args.read, extracted=args.extracted)
            results.append(row)
            print(mode, corner, row['hop_ps'], row['sum_ps'], row['carry_ps'], row['stages']['s'],
                  flush=True)
    save_results(words, results)


def save_results(words, results):
    sources = [*FILES, 'fused/keeper.spice', 'fused/candidate.py', 'fused/run.py',
               'pulses/chain.py', 'models.sha256', 'tile/shared.py', 'tile/trace.py',
               'area/count.py', 'area/estimate.py', 'area/hd.json']
    for row in results:
        if row['extracted']:
            sources += [*files(row['mode'], True), 'layout/deck.py']
    record = dict(words=words, resources=resources(), runs=results,
                  source_sha256={p:sha256((SURF/p).read_bytes()).hexdigest() for p in sources})
    prefix = 'results' if words == PILOT else 'pairs'
    suffix = '_extracted' if results[0]['extracted'] else ''
    dest = BUILD / f'{prefix}{suffix}.json'
    dest.write_text(json.dumps(record, indent=2)+'\n')


if __name__ == '__main__':
    main()
