"""Exercise a dual-rail two-bit adder with a transistor timing spine. Times are in ps."""

import argparse
from bisect import bisect_left, bisect_right
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
BUILD = SURF.parent / 'build/surfing/arithmetic'
sys.path.insert(0, str(SURF.parent))
from surfing import sweep
from surfing.pulses.chain import spine
from surfing.tile.shared import stage
from surfing.tile.trace import read_raw


PVT = {'tt': (1.8, 25), 'ff': (1.95, -40), 'ss': (1.4, -40)}
INPUTS = ['a0', 'a1', 'b0', 'b1']
OUTPUTS = ['s0', 's1', 's2']
# A and B are packed into bits 1:0 and 3:2. Alternate carries and quiet rails.
WORDS = [0, 15, 1, 5, 3, 9, 8, 7, 2, 13, 14, 10, 11, 6, 4, 12]
SETTINGS = {
    'tt': dict(period=1000, delay=50, width=180, step=4),
    'ff': dict(period=700, delay=35, width=120, step=3),
    'ss': dict(period=3000, delay=130, width=500, step=8),
}
# Extended path period, phase perturbation and additional launch intervals.
LINKS = {'tt': (550, 30, [220, 300, 420, 475]),
         'ff': (360, 20, [160, 200, 280, 315]),
         'ss': (1600, 90, [600, 900, 1250, 1400])}
DEPENDENCIES = ('arithmetic/add2.py', 'models.sha256', 'sweep.py', 'tile/shared.py', 'tile/trace.py',
                'and.spice', 'cells/dual.spice', 'pulses/chain.py', 'pulses/chain.spice',
                'io/io.spice')


def stages(links):
    """Insert optional matched pulse relays between the half and full adder."""
    nodes = [[('lo', 'sxor', 'a0', 'b0'), ('cy', 'sand', 'a0', 'b0'),
              ('ax', 'sbuf', 'a1'), ('bx', 'sbuf', 'b1')]]
    for i in range(links):
        nodes.append([(f'r{i}_{j}', 'sbuf', gate[0]) for j, gate in enumerate(nodes[-1])])
    s, c, a, b = [gate[0] for gate in nodes[-1]]
    nodes += [[('prop', 'sxor', a, b), ('gen', 'smaj', a, b, c),
               ('low', 'sbuf', s), ('cin', 'sbuf', c)],
              [('s0', 'sbuf', 'low'), ('s1', 'sxor', 'prop', 'cin'), ('s2', 'sbuf', 'gen')]]
    return nodes


def rails(node):
    return [node + 't', node + 'f']


def pwl(pin, starts, vdd, width, slew=30):
    lines = [f'V{pin} {pin} 0 PWL(0 0']
    previous = 0
    for start in starts:
        t = start - slew/2
        if t <= previous or width <= slew:
            raise ValueError(f'overlapping edges on {pin}')
        previous = t+width+slew
        lines.append(f'+ {t}p 0 {t+slew}p {vdd} {t+width}p {vdd} {t+width+slew}p 0')
    return '\n'.join(lines) + ')'


def ports(words, clocks, period, vdd):
    """Drive each TX data pin a quarter period before the next root edge."""
    lines = ['.include "../../../surfing/io/io.spice"',
             f'Vclear clear 0 PWL(0 {vdd} 100p {vdd} 130p 0)']
    for bit, key in enumerate(INPUTS):
        levels = [((word >> bit) & 1)*vdd for word in words]
        d = f'd{bit}'
        source = [f'V{d} {d} 0 PWL(0 {levels[0]}']
        for i in range(1, len(words)):
            t = clocks[i] - period/4
            source.append(f'+ {t-15}p {levels[i-1]} {t+15}p {levels[i]}')
        lines.append('\n'.join(source) + ')')
        lines.append(f'Xtx{bit} {d} f0 {key}t {key}f vdd surf_tx')
        lines.extend(f'C{rail} {rail} 0 1f' for rail in rails(key))
    for bit, key in enumerate(OUTPUTS):
        lines.append(f'Xrx{bit} {key}t {key}f clear q{bit} vdd surf_rx')
        lines.append(f'Cq{bit} q{bit} 0 6f')
    return lines


def deck(corner, name, period, delay, width, words=WORDS, links=0, assisted=True, step=4,
         shifts=None, tap_options=None, extra=1, shared=False, boundary=False):
    """Return a SPICE deck and stop time. The first clock rise is at 500 ps."""
    vdd, temp = PVT[corner]
    stages_ = stages(links)
    clocks = [500+i*period for i in range(len(words))]
    start = [t+delay+d for t, d in zip(clocks, shifts or [0]*len(words), strict=True)]
    stop = clocks[-1] + max(3*period, 300*len(stages_)+period)
    lines = [f'Add2 {name}', '.option scale=1u klu', f'.temp {temp}',
             '.param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0']
    if shared:
        lines.extend([f'.include "{corner}/models.spice"', f'.include "{corner}/and.spice"'])
    else:
        lines.append('.include "../models/lod.spice"')
        for library in [corner, 'mismatch']:
            for channel in 'np':
                model = f'sky130_fd_pr__{channel}fet_01v8__{library}.corner.spice'
                lines.append(f'.include "../models/{model}"')
        lines.append('.include "../../../surfing/and.spice"')
    for subckt in ['cells/dual.spice', 'pulses/chain.spice']:
        lines.append(f'.include "../../../surfing/{subckt}"')
    lines.append(f'Vdd vdd 0 {vdd}')
    probes = []
    if boundary:
        if not assisted or shifts:
            raise ValueError('transistor ports require a single timing source')
        lines.extend(ports(words, clocks, period, vdd))
        probes.extend(['q0', 'q1', 'q2', 'f0'])
    else:
        for bit, key in enumerate(INPUTS):
            for value, rail in zip([1, 0], rails(key)):
                times = [t for t, word in zip(start, words) if (word >> bit) & 1 == value]
                lines.append(pwl(rail, times, vdd, width) if times else f'V{rail} {rail} 0 0')
    taps = []
    if assisted:
        lines.append(pwl('clk', clocks, vdd, period/2))
        loads = ([len(INPUTS)] if boundary else []) + list(map(len, stages_))
        path = spine(len(loads), loads=loads, short=boundary, **(tap_options or {}))
        lines.append(path)
        taps = [f'f{i}' for i in range(int(boundary), len(loads))]
    nodes = []
    for i, gates in enumerate(stages_):
        for out, op, *args in gates:
            pins = [pin for arg in args for pin in rails(arg)]
            pins += [taps[i] if assisted else '0', *rails(out)]
            lines.append(f'X{out} {" ".join(pins)} vdd {op}')
            for rail in rails(out):
                cap = (3 if boundary else 6) if out in OUTPUTS else extra
                lines.append(f'C{rail} {rail} 0 {cap}f')
                nodes.append(rail)
    sources = (['clk'] if assisted else []) + [p for arg in INPUTS for p in rails(arg)]
    for node in nodes + taps + sources + probes:
        lines.append(f'.save v({node})')
    lines.extend(['.control', 'set num_threads=1', f'tran {step}p {stop}p 0 {step}p',
                  f'write {name}.raw', 'quit', '.endc', '.end'])
    return '\n'.join(lines)+'\n', stop


def simulate(corner, name, *args, work=None, **kw):
    work = work or BUILD
    work.mkdir(parents=True, exist_ok=True)
    if kw.get('shared'):
        stage(work / corner, corner)
    body, stop = deck(corner, name, *args, **kw)
    (work / f'{name}.sp').write_text(body)
    log = work / f'{name}.log'
    raw = work / f'{name}.raw'
    raw.unlink(missing_ok=True)
    subprocess.run(['ngspice', '-n', '-b', f'{name}.sp', '-o', log.name],
                   cwd=work, stdout=subprocess.DEVNULL, check=True,
                   env={**os.environ, 'OPENBLAS_NUM_THREADS': '1'})
    if any(s in log.read_text().lower() for s in ('warning', 'error', 'aborted')):
        raise RuntimeError(f'check simulation diagnostics in {log}')
    return read_raw(raw, stop)


def edges(t, volts, level):
    marks = {'rise_ps': [], 'fall_ps': []}
    for j in range(1, len(t)):
        a, b = volts[j-1], volts[j]
        if (a < level) != (b < level):
            stamp = t[j-1] + (level - a)*(t[j] - t[j-1])/(b - a)
            marks['rise_ps' if a < level else 'fall_ps'].append(round(stamp, 4))
    return marks


def trace(args, t, samples):
    """Keep all crossings, including extras before launch or during drain."""
    body, stop = deck(**args)
    period, delay, corner = (args[k] for k in ('period', 'delay', 'corner'))
    words = args.get('words', WORDS)
    bound = int(args.get('boundary', False))
    depth = 3 + bound + args.get('links', 0)
    taps = [f'f{i}' for i in range(depth)] if args.get('assisted', True) else []
    pins = {'inputs': list(map(rails, INPUTS)), 'outputs': list(map(rails, OUTPUTS)),
            'root': 'clk' if taps else None, 'taps': taps}
    if bound:
        pins['q'] = ['q0', 'q1', 'q2']
    source = {'rise_ps': 500, 'data_rise_ps': None if bound else 500+delay, 'period_ps': period,
              'stop_ps': stop, 'words': words}
    crossings = {key: edges(t, samples[key], PVT[corner][0]/2) for key in sorted(samples)}
    return {'name': 'add2', 'source': source, 'pins': pins, 'edges': crossings,
            'deck_args': args, 'deck_sha256': sha256(body.encode()).hexdigest()}


def events(report, rails_):
    ordered = []
    for rail in rails_:
        edges_ = report['edges'][rail]
        for start, end in zip(edges_['rise_ps'], edges_['fall_ps'], strict=True):
            if end <= start:
                raise ValueError(f'{rail} starts high')
            ordered.append((start, end, rail))
    return sorted(ordered)


def vectors(report):
    """Translate the measured pulses to the tile replay format."""
    def word(bit_events):
        return {'word': sum((rail.endswith('t') << i) for i, (_, _, rail) in enumerate(bit_events)),
                'rise_ps': [a for a, _, _ in bit_events],
                'width_ps': [round(b-a, 4) for a, b, _ in bit_events]}
    def bank(pins):
        return [word(w) for w in zip(*(events(report, r) for r in pins), strict=True)]
    pins = report['pins']
    taps = bank([[key] for key in pins['taps']])
    for row in taps:
        del row['word']
    return {'name': report['name'], 'timing': {'period_ps': report['source']['period_ps'],
            'corner': report['deck_args']['corner'], 'pulses': taps},
            'inputs': bank(pins['inputs']), 'outputs': bank(pins['outputs'])}


def write_json(path, result):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=2, allow_nan=False)+'\n')


def trials():
    for corner, p in SETTINGS.items():
        period, delta, scan = LINKS[corner]
        short = dict(corner=corner, **p, shared=True)
        long = dict(short, links=7, period=period, tap_options={'wn': 1.4})
        for key, args in [('add2', short), ('links', long)]:
            name = f'{corner}_{key}'
            yield dict(args, name=name)
            for mode in ['on', 'off']:
                yield dict(args, name=f'{name}_{mode}', assisted=mode == 'on',
                           shifts=[0, -delta, delta, 0], words=[7]*4)
        for test_period in scan:
            yield dict(long, name=f'{corner}_rate{test_period}', period=test_period)
        yield dict(long, name=f'{corner}_ports', boundary=True, delay=0, width=0)


def expected(word, links):
    """Expected rail at each level, with the output checked independently."""
    values = {name: (word >> i) & 1 for i, name in enumerate(INPUTS)}
    for row in stages(links):
        for out, op, *pins in row:
            n = sum(values[pin] for pin in pins)
            values[out] = n % 2 if op in ('sbuf', 'sxor') else int(n >= 2)
    if sum(values[k] << i for i, k in enumerate(OUTPUTS)) != (word & 3) + (word >> 2):
        raise ValueError('incorrect reference adder')
    return values


def overlap(report):
    """Half-supply overlap of sum n with the two half-adder outputs for n+1."""
    first = [events(report, rails(key))[1:] for key in ('lo', 'cy')]
    last = [events(report, rails(key))[:-1] for key in OUTPUTS]
    spans = [min(end for _, end, _ in row)-max(start for start, _, _ in row)
             for row in zip(*first, *last, strict=True)]
    return round(max(0, min(spans, default=0)), 4)


def check_order(args, launch, reference, clocks, pulses):
    """Match each tap and gate event to its upstream transition on that launch."""
    period = args['period']
    for i, root in enumerate(launch):
        if clocks:
            if pulses['clk'][i][:2] != (root, root+period/2):
                raise ValueError(f'wrong root pulse for launch {i}')
            for prior, tap in zip(clocks, clocks[1:]):
                if not 0 < pulses[tap][i][0] - pulses[prior][i][0] < period:
                    raise ValueError(f'{tap}: wrong timing wave for launch {i}')
        for key in INPUTS:
            start, end, _ = pulses[key][i]
            if args.get('boundary'):
                if not 0 < start-pulses['f0'][i][0] < period:
                    raise ValueError(f'{key}: wrong TX pulse for launch {i}')
            else:
                shift = args['shifts'][i] if 'shifts' in args else 0
                if start != root + args['delay'] + shift or end-start != args['width']:
                    raise ValueError(f'{key}: wrong data stimulus for launch {i}')
        for row in stages(args.get('links', 0)):
            for out, op, *pins in row:
                # A majority decision can precede the third arriving input.
                starts = sorted(pulses[k][i][0] for k in pins
                                if op != 'smaj' or reference[i][k] == reference[i][out])
                ready = starts[1] if op == 'smaj' else starts[-1]
                if not 0 < pulses[out][i][0] - ready < period:
                    raise ValueError(f'{out}: wrong data wave for launch {i}')


def receiver(report, t, samples, launch, outputs, vdd):
    """Check all changes of Q, including the initial clear and final drain."""
    period = report['source']['period_ps']
    arrivals = []
    margins = []
    for bit in range(3):
        pin = f'q{bit}'
        edges_ = report['edges'][pin]
        changes = sorted((stamp, int(edge == 'rise_ps'))
                         for edge, stamps in edges_.items() for stamp in stamps)
        if samples[pin][0] > .1*vdd:
            raise ValueError(f'{pin}: clear failed')
        previous = 0
        for i, row in enumerate(outputs):
            value = (row['word'] >> bit) & 1
            at = launch[i] + 2*period
            if value != previous:
                if not changes:
                    raise ValueError(f'{pin}: missing change for launch {i}')
                stamp, actual = changes.pop(0)
                if actual != value or not row['rise_ps'][bit] < stamp < at - 20:
                    raise ValueError(f'{pin}: wrong change for launch {i} at {stamp} ps')
                arrivals.append(stamp-launch[i])
            previous = value
            # Include the samples just beyond each side of the observation band.
            lo, hi = bisect_right(t, at-20)-1, bisect_left(t, at+20)+1
            levels = samples[pin][lo:hi]
            margins.append(min(levels) if value else vdd-max(levels))
            if margins[-1] < .9*vdd:
                raise ValueError(f'{pin}: invalid level at launch {i} + two periods')
        if changes:
            raise ValueError(f'{pin}: extra change at {changes[0][0]} ps')
    return {'q_edges': len(arrivals), 'q_change_ps': [round(min(arrivals), 3), round(max(arrivals), 3)],
            'q_sample_ps': 2*period, 'q_guard_ps': 20, 'q_min_swing_v': round(min(margins), 5)}


def measure(report, t, samples):
    """Check pulse polarity, levels and one common result window over the stream."""
    args, pins = report['deck_args'], report['pins']
    words, period = report['source']['words'], args['period']
    launch = [500 + i * period for i in range(len(words))]
    vdd = PVT[args['corner']][0]
    reference = [expected(w, args.get('links', 0)) for w in words]
    rises, widths, high, quiet, window = [], [], [], [], []
    nodes = list(reference[0])
    clocks = ([pins['root']] + pins['taps']) if pins['root'] else []
    ordered = {}
    for node in clocks + nodes:
        group = [node] if node in clocks else rails(node)
        pulses = ordered[node] = events(report, group)
        if any(max(samples[key][0], samples[key][-1]) > .1*vdd for key in group):
            raise ValueError(f'{node}: initial or final level is not low')
        if len(pulses) != len(words):
            raise ValueError(f'{node}: expected {len(words)} pulses, found {len(pulses)}')
        for i, (a, b, rail) in enumerate(pulses):
            if i and a <= pulses[i-1][1]:
                raise ValueError(f'{node}: overlap at launch {i}')
            if a < launch[i] or rail != (node if node in clocks else group[1-reference[i][node]]):
                raise ValueError(f'{node}: wrong pulse at launch {i} ({rail} at {a} ps)')
            start = bisect_left(t, a)
            end = bisect_right(t, b)
            peak = max(samples[rail][start:end], default=0)
            if peak < .9*vdd:
                raise ValueError(f'{node}: runt at launch {i}, peak {peak:.3f} V')
            if node not in OUTPUTS:
                continue
            other = group[reference[i][node]]
            high.append(peak)
            quiet.append(max(samples[other][start:end]))
            rises.append(a-launch[i])
            widths.append(b-a)
            # Restrict to the contiguous plateau containing this pulse's peak.
            y = samples[rail]
            left = right = y.index(peak, start, end)
            while left > start and y[left-1] >= .9*vdd:
                left -= 1
            while right+1 < end and y[right+1] >= .9*vdd:
                right += 1
            window.append((t[left]-launch[i], t[right]-launch[i]))
    check_order(args, launch, reference, clocks, ordered)
    if max(quiet) > .3*vdd:
        raise ValueError(f'inactive result exceeds 30% of supply ({max(quiet):.3f} V)')
    lo, hi = max(a for a, _ in window), min(b for _, b in window)
    if hi <= lo and 'shifts' not in args:
        raise ValueError('no common result window')
    words_out = vectors(report)['outputs']
    terminal = [samples[key] for bit in OUTPUTS for key in rails(bit)]
    result = {'output_words': [row['word'] for row in words_out],
              'overlap_ps': overlap(report),
              'result_rise_ps': [round(min(rises), 3), round(max(rises), 3)],
              'width_ps': [round(min(widths), 3), round(max(widths), 3)],
              'window_ps': [round(lo, 3), round(hi, 3)],
              'result_range_v': [round(min(map(min, terminal)), 5), round(max(map(max, terminal)), 5)],
              'min_active_peak_v': round(min(high), 5), 'max_inactive_v': round(max(quiet), 5)}
    if 'shifts' in args:
        pair = [words_out[i]['rise_ps'] for i in (1, 2)]
        result['pair_rise_ps'] = pair
        result['spread_ps'] = [round(abs(b-a-period), 4) for a, b in zip(*pair)]
    if args.get('boundary'):
        result.update(receiver(report, t, samples, launch, words_out, vdd))
    return result


def check(args, work, dest, *, saved=False):
    name = args['name']
    if saved:
        body, stop = deck(**args)
        if body != (work / f'{name}.sp').read_text():
            raise ValueError(f'stale deck {name}')
        log = (work / f'{name}.log').read_text().lower()
        if any(s in log for s in ('warning', 'error', 'aborted')):
            raise ValueError(f'check diagnostics for {name}')
        t, samples = read_raw(work / f'{name}.raw', stop)
    else:
        t, samples = simulate(**args, work=work)
    data = trace(args, t, samples)
    summary = {'name': name, 'corner': args['corner'], 'period_ps': args['period'],
               'launches': len(data['source']['words']), 'deck_sha256': data['deck_sha256']}
    try:
        result = measure(data, t, samples)
    except ValueError as e:
        if '_rate' not in name:
            raise
        edges_ = data['edges']
        counts = {pin: len(edges_[pin]['rise_ps']) for pin in ['clk', *data['pins']['taps']]}
        for key in OUTPUTS:
            counts[key] = sum(len(edges_[rail]['rise_ps']) for rail in rails(key))
        failed = dict(summary, passed=False, reason=str(e), rise_counts=counts)
        if all(n == summary['launches'] for n in counts.values()):
            failed['output_words'] = [row['word'] for row in vectors(data)['outputs']]
        return failed
    if name.endswith(('add2', 'links', 'ports')):
        path = dest / 'traces' / f'{name}.json'
        write_json(path, data)
        summary['trace_sha256'] = sha256(path.read_bytes()).hexdigest()
        write_json(dest / f'{name}.json', vectors(data))
    passed = result['window_ps'][1] > result['window_ps'][0]
    if not passed:
        result['reason'] = 'no common result window'
    return dict(summary, passed=passed, **result)


def evidence(runs):
    version = subprocess.check_output(['ngspice', '-v'], text=True)
    return {'ngspice': next(line.split()[1] for line in version.splitlines() if 'ngspice-' in line),
            'model_revision': sweep.REV,
            'source_sha256': {key: sha256((SURF/key).read_bytes()).hexdigest()
                              for key in DEPENDENCIES},
            'corners': {key: {'vdd_v': vdd, 'temp_c': temp} for key, (vdd, temp) in PVT.items()},
            'runs': runs}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--quick', action='store_true', help='run only the short TT stream')
    parser.add_argument('--out', type=Path, help='isolated study directory')
    options = parser.parse_args()
    sweep.fetch_models()
    work = dest = BUILD
    if options.out:
        dest = options.out.resolve()
        work = dest / 'build/surfing/arithmetic'
        for key in ['cells/dual.spice', 'pulses/chain.spice', 'io/io.spice']:
            target = dest / 'surfing' / key
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((SURF / key).read_bytes())
    if options.quick:
        result = check(next(trials()), work, dest)
        write_json(dest / 'quick.json', result)
        print(json.dumps(result))
        if not result['passed']:
            raise SystemExit(1)
        return
    runs = []
    for args in trials():
        result = check(args, work, dest)
        runs.append(result)
        print(args['name'], result.get('reason', 'pass'), flush=True)
    write_json(dest / 'results.json', evidence(runs))


if __name__ == '__main__':
    main()
