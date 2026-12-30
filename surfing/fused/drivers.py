"""Drive both full-adder outputs through the preceding three transistor cells."""

from argparse import ArgumentParser
from bisect import bisect_left
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE.parents[2]/'wave-eda'))
from surfing.fused import aperture as ap, candidate, skew
from surfing.cells.width import run as width
from surfing.native import flight, keeper
from surfing import model


def fixture(spec):
    """Recover the boundary one level earlier and check it against the saved limit."""
    config = {} if spec['spine_um'] == .95 else dict(timing=flight.KEEPER_CHAIN, tx=flight.ACCEL_TX)
    case = keeper.configure(spec['design'], spec['corner'], **config)
    nodes = {n['id']:n for n in case.graph['nodes']}
    target = nodes[spec['node']]
    carry, = [n for n in nodes.values() if n['op'] == 'smaj' and n['args'] == target['args']]
    drivers = [nodes[p] for p in target['args']]
    fanout = Counter(p for n in nodes.values() for p in n['args'])
    if any(fanout[p] != 2 for p in target['args']):
        raise ValueError('missing a driver load')
    cells = [*drivers, carry, target]
    boundary = sorted({p for n in drivers for p in n['args']})
    loads = [1, 1, 1, 1 + 5*max(1, fanout[carry['id']]), spec['load_ff']]
    rows = spec['launches_ps']
    # Beyond the measured prefix, the timing model repeats the last pulse.
    skip = min(rows[0]['launch'], len(case.chain['leaves'])-1)
    words = [0]*skip + [r['word'] for r in rows]
    timing, inputs, _ = keeper.schedule(case.graph, case.chain, case.io, words)
    trace = model.replay(case.graph, case.cells, timing, inputs, trace=True)['trace']
    taps = model.pulse_train(timing, len(words), case.graph['depth'])
    records = []
    level = target['level']
    for i, row in enumerate(rows, start=skip):
        events = trace[i]
        idx = min(i, len(case.chain['leaves'])-1)
        leaf = case.chain['leaves'][idx]
        origin = taps[i][level-1]
        for j, p in enumerate(target['args']):
            pulse = events[p]
            if (pulse['bit'] != int(row['pattern'][j])
                    or abs(pulse['width_ps'] - row['width_ps'][j]) > 1e-5
                    or abs(pulse['rise_ps'] - origin - row['rise_minus_fast_ps'][j]) > 1e-5):
                raise ValueError(f'input {p} disagrees with archived schedule')
        phases = [(round(taps[i][k-1]-origin, 5), leaf['width_ps'][k], leaf['slew_ps'][k])
                  for k in (level-1, level)]
        pins = [(events[p]['bit'], round(events[p]['rise_ps']-origin, 5),
                 round(events[p]['width_ps'], 5)) for p in boundary]
        records.append(dict(phases=phases, pins=pins, expected=[events[n['id']]['bit'] for n in cells]))
    return dict(cells=cells, boundary=boundary, records=records, loads_ff=loads)


def names(n):
    return [f'p{n}t', f'p{n}f']


def probes(n):
    join = '_' if n['op'] == 'sxor3' else '.'
    return names(n['id']) + [f"xg{n['id']}.{pin}" for pin in
                             ('gt','gf',f'xt{join}pre', f'xf{join}pre')]


def deck(spec, part, wide):
    c = ap.CORNERS[spec['corner']]
    records = part['records']
    period = spec['period_ps']
    origins = [i*period + 2*c.width for i in range(len(records))]
    stop = (len(records)+1)*period+1
    lines = ['Full adder with connected drivers', '.option scale=1u klu', f'.temp {c.temp}',
             '.param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0',
             '.include "models.spice"', '.include "and.spice"', width.devices(),
             candidate.source('keeper_layout'), f'Vdd vdd 0 {c.volts}']
    for j, p in enumerate(part['boundary']):
        for bit, name in zip((1,0), names(p)):
            pulses = []
            for t, frame in zip(origins, records):
                value, timing, duration = frame['pins'][j]
                if value == bit:
                    pulses.append((t+timing, duration, c.slew))
            lines.append(width.pwl(name, pulses, c.volts))
    for j in range(2):
        pulses = []
        for t, frame in zip(origins, records):
            phase, duration, slew = frame['phases'][j]
            pulses.append((t+phase, duration, slew/.6))
        lines.append(width.pwl(f'fast{j}', pulses, c.volts))
    for i, (n, cap) in enumerate(zip(part['cells'], part['loads_ff'], strict=True)):
        op = 'wsbuf' if wide and n['op'] == 'sbuf' else n['op']
        args = [pin for p in n['args'] for pin in names(p)]
        out = names(n['id'])
        lines.append(' '.join([f"Xg{n['id']}", *args, f'fast{int(i>=3)}', *out, 'vdd', op]))
        lines.extend(f'C{pin} {pin} 0 {cap}f' for pin in out)
        lines.append('.save ' + ' '.join(f'v({p})' for p in probes(n)))
    lines.extend(['.control', 'set num_threads=1', f'tran {c.step}p {stop}p 0 {c.step}p',
                  'write trace.raw all', 'quit', '.endc', '.end', ''])
    return '\n'.join(lines), origins, stop


def event(time, data, node, bit, c, origin, begin, end):
    lo, hi = bisect_left(time, begin), bisect_left(time, end)
    samples = [data[p] for p in probes(node)]
    rows = [[time[j]*1e-12, *(s[j] for s in samples)] for j in range(lo, hi)]
    passed = ap.measure(rows, bit, begin, c)
    active = samples[1-bit][lo:hi]
    marks = ap.edges(time[lo:hi], active, c.volts/2)
    result = dict(passed=bool(passed), active_v=round(max(active), 5),
                  wrong_v=round(max(samples[bit][lo:hi]), 5))
    if len(marks['rise_ps']) == len(marks['fall_ps']) == 1:
        result.update(rise_ps=round(marks['rise_ps'][0]-origin, 3),
                      width_ps=round(marks['fall_ps'][0]-marks['rise_ps'][0], 3))
    return result


def simulate(spec, part, wide, read):
    c = ap.CORNERS[spec['corner']]
    name = '_'.join(str(spec[k]) for k in ('spine_um','corner','design','launches'))
    dest = ap.bench.BUILD / f'drivers_{name}_{int(wide)}'
    body, origins, stop = deck(spec, part, wide)
    candidate.simulate(dest, spec['corner'], {'run.sp':body}, read)
    time, data = ap.bench.read_raw(dest/'trace.raw', stop)
    period = spec['period_ps']
    # Check the whole trace for pulses outside the launch windows, including
    # a late second discharge on the final word.
    offsets = [1.5*c.width]*3 + [.75*c.width]*2
    for node, offset in zip(part['cells'], offsets, strict=True):
        lo = bisect_left(time, origins[0]-offset)
        hi = bisect_left(time, origins[-1]-offset+period)
        for pin in names(node['id']):
            if max(data[pin][:lo] + data[pin][hi:]) >= c.volts/2:
                raise ValueError(f'out-of-slot pulse at {dest} on {pin}')
    measured = []
    for t, frame in zip(origins, part['records']):
        events = []
        for n, bit, offset in zip(part['cells'], frame['expected'], offsets, strict=True):
            # The preceding level switches earlier. Check its recovery before its
            # next data pulse, and the adder's recovery before its next inputs.
            start = t - offset
            events.append(event(time, data, n, bit, c, t, start, start+period))
        row = dict(passed=all(e['passed'] for e in events), events=events)
        if all('rise_ps' in e for e in events[:3]):
            rise = max(e['rise_ps'] for e in events[:3])
            fall = min(e['rise_ps']+e['width_ps'] for e in events[:3])
            row['overlap_ps'] = round(fall-rise, 3)
        measured.append(row)
    return dict(wide=wide, deck_sha256=sha256(body.encode()).hexdigest(), measured=measured)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--read', action='store_true')
    parser.add_argument('--corner', choices=ap.CORNERS, action='append')
    parser.add_argument('--spine', choices=skew.FILES, action='append')
    args = parser.parse_args()
    ap.run.sweep.fetch_models()
    results = []
    for spine in args.spine or ('1.15', '.95'):
        specs = list(skew.cases(spine))
        for corner in args.corner or ('ss', 'ff', 'tt'):
            for spec in specs:
                if spec['corner'] != corner:
                    continue
                part = fixture(spec)
                modes = [simulate(spec, part, wide, args.read) for wide in (False, True)]
                results.append(dict(**spec, part=part, modes=modes))
                print(spine, corner, spec['design'], spec['launches'],
                      [[(r['passed'],r.get('overlap_ps'),r['events'][-1]['active_v'])
                        for r in mode['measured']] for mode in modes], flush=True)
    (ap.bench.BUILD/'drivers.json').write_text(json.dumps(results,indent=2)+'\n')


if __name__ == '__main__':
    main()
