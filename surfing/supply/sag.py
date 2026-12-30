"""Apply a transient supply sag to the timing chain and adder, separately or together."""

import argparse
from bisect import bisect_left, bisect_right
from hashlib import sha256
from math import ceil
import os
from pathlib import Path
import subprocess
import sys


HERE = Path(__file__).resolve().parent
SURF = HERE.parent
sys.path.insert(0, str(SURF.parent))

from surfing.arithmetic import add2
from surfing.tile import shared, trace


BUILD = add2.sweep.BUILD / 'supply'
WORDS = [0, 15, 1, 5, 3]
PERIOD = 550
LINKS = 7
ROOTS = [500+i*PERIOD for i in range(len(WORDS))]
STAGES = add2.stages(LINKS)
TAPS = ['clk'] + [f'f{i}' for i in range(1+len(STAGES))]
VDD, TEMP = add2.PVT['tt']
GUARD = 20
OFFSETS = (0, 100, PERIOD//2)
# Choose once from both quiet streams. Verify this choice with calibration().
EXTRA = 6
LAG = 400
REFINE = ('on_timing', 'off_both')
STROBES = [f'f{i}' for i in range(len(STAGES)+1, len(STAGES)+1+EXTRA)]


def supply(node, mv):
    """Sag during the second word, with 100 ps ramps and a 1 ns plateau."""
    start = ROOTS[1]
    low = round(VDD - mv/1000, 3)
    return (f'V{node} {node} 0 PWL(0 {VDD} {start-150}p {VDD} {start-50}p {low} '
            f'{start+950}p {low} {start+1050}p {VDD})\n.save v({node})')


def deck(name, assist, logic_mv=0, timing_mv=0, extended=False, step=4):
    """Keep the TT port deck's devices, I/O supplies, stimuli and loads."""
    body, stop = add2.deck('tt', name, PERIOD, 0, 0, words=WORDS, links=LINKS,
                           tap_options={'wn': 1.4}, shared=True, boundary=True, step=step)
    if extended:
        # Regenerate the entire spine to preserve end loading and pulse shaping.
        loads = [len(add2.INPUTS)] + list(map(len, STAGES))
        base = add2.spine(len(loads), loads=loads, short=True, wn=1.4)
        if body.count(base) != 1:
            raise ValueError('cannot identify original spine')
        longer = add2.spine(len(loads)+EXTRA, loads=loads+[0]*EXTRA, short=True, wn=1.4)
        body = body.replace(base, longer + ''.join(f'.save v({pin})\n' for pin in STROBES))
    lines = [f'Add2 {name}', supply('logic', logic_mv), supply('timing', timing_mv)]
    gates = {f'X{gate[0]}': f'f{i}' for i, stage in enumerate(STAGES, 1) for gate in stage}
    for line in body.splitlines()[1:]:
        if line.startswith('Xf'):
            line = line.replace(' vdd ', ' timing ')
        elif line.startswith('X') and not line.startswith(('Xtx', 'Xrx')):
            fields = line.split()
            tap = gates.pop(fields[0])
            if fields[-5] != tap or fields[-2] != 'vdd':
                raise ValueError(f'unexpected gate pins: {line}')
            fields[-2] = 'logic'
            if not assist:
                fields[-5] = '0'
                lines.append(f'Cpad_{fields[0]} {tap} 0 5f')
            line = ' '.join(fields)
        lines.append(line)
    if gates:
        raise ValueError(f'missing adder gates: {gates}')
    return '\n'.join(lines) + '\n', stop


def run(name, *args, **kwargs):
    return simulate(name, *deck(name, *args, **kwargs))


def simulate(name, body, stop):
    log = BUILD / f'{name}.log'
    raw = BUILD / f'{name}.raw'
    (BUILD / f'{name}.sp').write_text(body)
    raw.unlink(missing_ok=True)
    print(name, flush=True)
    subprocess.run(['ngspice', '-n', '-b', f'{name}.sp', '-o', log.name],
                   cwd=BUILD, stdout=subprocess.DEVNULL, check=True,
                   env={**os.environ, 'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1'})
    if any(s in log.read_text().lower() for s in ('warning', 'error', 'aborted')):
        raise RuntimeError(f'check simulation diagnostics in {log}')
    return trace.read_raw(raw, stop)


def pulses(t, samples, taps=TAPS):
    """Validate every pulse using 0.9 V crossings and each driver's local swing."""
    expected = [add2.expected(w, LINKS) for w in WORDS]
    result = {}
    peaks, quiet = [], []
    for node in [*taps, *expected[0]]:
        group = [node] if node in taps else add2.rails(node)
        if node == 'clk' or node in add2.INPUTS:
            local = None
        elif node in taps:
            local = samples['timing']
        else:
            local = samples['logic']
        edges = {pin: add2.edges(t, samples[pin], VDD/2) for pin in group}
        if any(max(samples[pin][0], samples[pin][-1]) > .1*VDD for pin in group):
            raise ValueError(f'{node}: initial or final level high')
        wave = result[node] = add2.events({'edges': edges}, group)
        if len(wave) != len(WORDS):
            raise ValueError(f'{node}: expected {len(WORDS)} pulses, found {len(wave)}')
        for i, (a, b, pin) in enumerate(wave):
            if (i and a <= wave[i-1][1]) or a < ROOTS[i]:
                raise ValueError(f'{node}: overlap or early pulse at launch {i}')
            if node not in taps and pin != group[1-expected[i][node]]:
                raise ValueError(f'{node}: wrong rail at launch {i}')
            lo, hi = bisect_left(t, a), bisect_right(t, b)
            peaks.append(max(samples[pin][j]/(local[j] if local is not None else VDD)
                             for j in range(lo, hi)))
            if peaks[-1] < .9:
                raise ValueError(f'{pin}: runt pulse at launch {i}')
            if node in add2.OUTPUTS:
                quiet.append(max(samples[group[expected[i][node]]][lo:hi]))
    if max(quiet) > .3*VDD:
        raise ValueError('inactive result exceeds 30% of receiver supply')
    add2.check_order(dict(period=PERIOD, boundary=True, links=LINKS), ROOTS, expected, taps, result)
    return result, round(min(peaks), 5), round(max(quiet), 5)


def receiver(t, samples, pulses):
    """Check Q changes and retained words independently of the two-period deadline."""
    expected = [(w & 3)+(w >> 2) for w in WORDS]
    changes = {}
    for bit, output in enumerate(add2.OUTPUTS):
        pin = f'q{bit}'
        volts = samples[pin]
        if volts[0] > .1*VDD:
            raise ValueError(f'{pin}: clear failed')
        levels = [add2.edges(t, volts, f*VDD) for f in (.1, .5, .9)]
        transitions = changes[pin] = []
        prev = 0
        for i, word in enumerate(expected):
            value = (word >> bit) & 1
            if value != prev:
                direction = 'rise_ps' if value else 'fall_ps'
                if not all(level[direction] for level in levels):
                    raise ValueError(f'{pin}: missing transition for launch {i}')
                leave, cross, settle = (level[direction].pop(0)
                                        for level in (levels if value else levels[::-1]))
                until = pulses[output][i+1][0] if i+1 < len(WORDS) else t[-1]
                if not pulses[output][i][0] < leave < cross < settle < until:
                    raise ValueError(f'{pin}: wrong transition at launch {i}')
                transitions.append([i, leave, cross, settle])
            prev = value
        if any(row[key] for row in levels for key in row):
            raise ValueError(f'{pin}: extra Q change')
    return changes


def observation(changes, times):
    """Recheck the fixed-width guard as the observation time moves later."""
    if len(times) != len(WORDS) or any(a >= b for a, b in zip(times, times[1:])):
        raise ValueError('need one ordered read per launch')
    setup, hold, misses = [], [], []
    for pin, edges in changes.items():
        for i, leave, _, settle in edges:
            setup.append(times[i] - GUARD - settle)
            if setup[-1] < 0:
                misses.append([i, pin])
            if i:
                hold.append(leave - (times[i-1] + GUARD))
                if hold[-1] < 0:
                    misses.append([i-1, pin])
    return dict(setup_ps=round(min(setup), 3), hold_ps=round(min(hold), 3),
                missed_bits=sorted(misses))


def span(values):
    return [round(min(values), 3), round(max(values), 3)]


def read_times(arrivals):
    times = {str(offset): [root + 2*PERIOD + offset for root in ROOTS] for offset in OFFSETS}
    for pin, delay in (('f10', LAG), (STROBES[-1], 0)):
        if pin in arrivals:
            times[pin] = [root + dt + delay for root, dt in zip(ROOTS, arrivals[pin], strict=True)]
    return times


def strobe_metrics(t, volts, pulses):
    """Measure the potential clock at the fixed 1.8 V interface thresholds."""
    lo, hi = (add2.edges(t, volts, level*VDD) for level in (.2, .8))
    rise = [b-a for a, b in zip(lo['rise_ps'], hi['rise_ps'], strict=True)]
    fall = [b-a for a, b in zip(hi['fall_ps'], lo['fall_ps'], strict=True)]
    if len(rise) != len(pulses) or len(fall) != len(pulses) or min(rise+fall) <= 0:
        raise ValueError('invalid strobe slew crossings')
    return dict(strobe_width_ps=span([b-a for a, b, _ in pulses]),
                strobe_spacing_ps=span([b[0]-a[0] for a, b in zip(pulses, pulses[1:])]),
                strobe_low_ps=span([b[0]-a[1] for a, b in zip(pulses, pulses[1:])]),
                strobe_rise_slew_ps=span(rise), strobe_fall_slew_ps=span(fall),
                min_strobe_peak_v=round(min(max(volts[bisect_left(t, a):bisect_right(t, b)])
                                            for a, b, _ in pulses), 4))


def measure(t, samples, extended=False):
    wave, peak, quiet = pulses(t, samples, TAPS + (STROBES if extended else []))
    changes = receiver(t, samples, wave)
    # Save the same launch and bit order in quiet and perturbed cases.
    pins = ['f0', 'f10', *add2.OUTPUTS]
    if extended:
        pins.append(STROBES[-1])
    arrivals = {pin: [round(a-root, 4) for (a, _, _), root in zip(wave[pin], ROOTS, strict=True)]
                for pin in pins}
    times = read_times(arrivals)
    if t[-1] < max(ticks[-1] for ticks in times.values()) + GUARD:
        raise ValueError('trace stops before final observation')
    windows = {key: observation(changes, ticks) for key, ticks in times.items()}
    result = dict(q_changes=changes, observation=windows)
    if extended:
        strobe = STROBES[-1]
        result.update(strobe_metrics(t, samples[strobe], wave[strobe]))
    tx_hold = min(root-PERIOD/4-15-fall for root, (_, fall, _) in
                  zip(ROOTS[1:], wave['f0'][:-1], strict=True))
    result.update(logic_v=span(samples['logic']), timing_v=span(samples['timing']),
                  min_peak_fraction=peak, max_inactive_v=quiet, rise_ps=arrivals,
                  min_tx_hold_ps=round(tx_hold, 3))
    if result['min_tx_hold_ps'] <= 0:
        raise ValueError('static TX stimulus changes before f0 falls')
    return result


def shifts(result, nominal):
    """Measure root-referenced and final-tap-referenced timing on matched pulses."""
    wave = result['rise_ps']
    base = nominal['rise_ps']

    def delta(pin):
        return [a-b for a, b in zip(wave[pin], base[pin], strict=True)]

    tap = delta('f10')
    outputs = [d for pin in add2.OUTPUTS for d in delta(pin)]
    phase = [d-t for pin in add2.OUTPUTS for d, t in zip(delta(pin), tap, strict=True)]
    return dict(f10_shift_ps=span(tap), sum_shift_ps=span(outputs), phase_shift_ps=span(phase))


def reference(params):
    return ('on' if params['assist'] else 'off') + ('_strobe' if params['extended'] else '')


def trials():
    for mode in ('on', 'off', 'on_strobe', 'off_strobe'):
        for suffix, logic, timing in [('', 0, 0), ('_logic', 180, 0),
                                      ('_timing', 0, 180), ('_both', 180, 180)]:
            name = mode + suffix
            params = dict(assist=mode.startswith('on'), logic_mv=logic,
                          timing_mv=timing, extended=mode.endswith('_strobe'), step=4)
            yield name, params
            if name in REFINE:
                yield name + '_fine', dict(params, step=2)


def verify_stimulus(t, samples, logic_mv, timing_mv, **_):
    for node, mv in [('logic', logic_mv), ('timing', timing_mv)]:
        for stamp, measured in zip(t, samples[node], strict=True):
            rel = stamp - ROOTS[1]
            weight = max(0, min(1, (rel + 150)/100, (1050 - rel)/100))
            if abs(measured - (VDD - weight*mv/1000)) > 1e-6:
                raise ValueError(f'{node}: wrong supply at {stamp} ps')


def calibration(rows):
    """Fit one delay to both quiet controls using their earliest feasible reads."""
    required, hops = [], []
    for key in ('on', 'off'):
        row = rows[key]
        taps = row['rise_ps']
        for start, end in zip(taps['f0'], taps['f10'], strict=True):
            hops.append((end-start)/len(STAGES))
        for changes in row['q_changes'].values():
            for i, _, _, settle in changes:
                required.append(settle + GUARD - ROOTS[i] - taps['f10'][i])
    count = ceil(max(required) / min(hops))
    return dict(required_ps=round(max(required), 3), min_hop_ps=round(min(hops), 3),
                extra_taps=count, lag_ps=ceil(count*min(hops)))


def tool_version():
    version = subprocess.check_output(['ngspice', '-v'], text=True)
    return next(line.split()[1] for line in version.splitlines() if 'ngspice-' in line)


def evidence(rows):
    sources = (*add2.DEPENDENCIES, 'supply/sag.py')
    fit = calibration(rows)
    if (fit['extra_taps'], fit['lag_ps']) != (EXTRA, LAG):
        raise ValueError(f'quiet controls imply a different calibration: {fit}')
    return dict(calibration=fit, ngspice=tool_version(), model_revision=add2.sweep.REV,
                source_sha256={key: sha256((SURF/key).read_bytes()).hexdigest()
                               for key in sources}, corner='tt', temp_c=TEMP, nominal_v=VDD,
                period_ps=PERIOD, guard_ps=GUARD, root_ps=ROOTS, words=WORDS, runs=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--quick', action='store_true',
                        help='run both quiet controls and assisted logic sag')
    args = parser.parse_args()
    add2.sweep.fetch_models()
    shared.stage(BUILD / 'tt', 'tt')
    rows = {}
    for name, params in trials():
        if args.quick and name not in ('on', 'off', 'on_logic'):
            continue
        t, samples = run(name, **params)
        verify_stimulus(t, samples, **params)
        row = measure(t, samples, params['extended'])
        rows[name] = row
        row['step_ps'] = params['step']
        if not name.endswith('_fine'):
            row.update(shifts(row, rows[reference(params)]))
        row['deck_sha256'] = sha256((BUILD / f'{name}.sp').read_bytes()).hexdigest()
        print(name, row['observation'], flush=True)
    add2.write_json(BUILD / ('quick.json' if args.quick else 'results.json'), evidence(rows))


if __name__ == '__main__':
    main()
